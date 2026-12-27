# Tomato Live — System Architecture

## 1. System Architecture Diagram

```mermaid
flowchart LR
    UI["Frontend (public/: HTML5, CSS3, Vanilla JS, Leaflet, Chart.js, Fetch SSE)"]
    API["FastAPI API (app/main.py, api/index.py)"]
    PG[("PostgreSQL (Orders, Riders, Offers, Assignments, Outbox)")]
    RGEO[("Redis GEO + Heartbeats (riders:geo, rider:hb:{id})")]
    RSTR[("Redis Streams + Pub/Sub (dispatch:orders, order:events:{id})")]
    WRK["Async Dispatch Worker (app/workers/dispatch_worker.py)"]
    GROQ["Groq AI (openai/gpt-oss-20b)"]

    UI -->|"HTTP / Bearer JWT / Fetch ReadableStream SSE"| API
    API -->|"Transactional Writes + Outbox"| PG
    API -->|"GEOADD / SETEX / Rate Limit Lua"| RGEO
    API -->|"Best-effort XADD / SUBSCRIBE"| RSTR
    API -->|"Read-only Tool Calls"| GROQ
    WRK -->|"Outbox Relay + FOR UPDATE SKIP LOCKED + clock_timestamp()"| PG
    WRK -->|"GEOSEARCH + Heartbeat Filter"| RGEO
    WRK -->|"XREADGROUP / XAUTOCLAIM / XACK / PUBLISH"| RSTR
```

---

## 2. Module Responsibilities

- `app/main.py` & `api/index.py`: FastAPI application factory, exception handlers, CORS, `/health`, `/metrics`, Swagger `/docs`, static `public/` mount, and Vercel ASGI entrypoint.
- `app/config.py` & `app/database.py`: Pydantic settings, `.env` loading, `GROQ_API_KEY` -> `LLM_API_KEY` fallback, Neon/PostgreSQL URL normalization (`postgres://`/`postgresql://` -> `postgresql+asyncpg://` & `postgresql+psycopg2://`), SSL `connect_args`, and serverless pool sizing.
- `app/api/routes/`:
  - `eval_contract.py`: Mandatory evaluator endpoints (`/api/eval/actors`, `/api/orders`, `/api/orders/{id}/status`, `/api/riders/{id}/location`, `/api/riders/{id}/offers`, `/api/riders/{id}/offers/{offerId}/accept`, `/api/orders/{id}/track`, `/api/payments/webhook`, `/api/support/ask`).
  - `frontend_api.py`: Role-scoped UI helper routes (`GET /api/restaurants`, `GET /api/orders`, `GET /api/restaurant/orders`, `GET /api/rider/orders`, `GET /api/admin/overview`, `POST /api/demo/orders/{order_id}/pay`).
  - `auth.py`, `orders.py`, `riders.py`, `payments.py`, `support.py`, `dispatch.py`: Versioned `/api/v1/*` routes and operational metrics.
- `app/services/`:
  - `order_service.py`: Order creation (`Idempotency-Key` SHA-256 verification), legal state transitions, payment gating, and transactional `OutboxEvent` creation.
  - `dispatch_service.py`: Nearest-rider `GEOSEARCH`, capacity reservation, offer creation/acceptance/expiration (`clock_timestamp()`), delivery completion, and stranded-order reconciliation.
  - `rider_service.py`: Pipelined Redis `GEOADD`, 60s `SETEX` heartbeat, monotonic timestamp freshness, and throttled PostgreSQL location persistence.
  - `tracking_service.py`: SSE Pub/Sub subscription before initial snapshot, Haversine ETA, and batching-aware route ETA.
  - `support_service.py`: Groq OpenAI-compatible multi-round tool-calling loop, strict customer ownership checks, authoritative fact guard, and deterministic fallback.
  - `batching_service.py` & `surge_service.py`: Route-aware batching (`BATCHING_ENABLED`) and surge-aware search radius expansion (`SURGE_ENABLED`).
- `app/workers/dispatch_worker.py`: Standalone worker running Redis Streams `XREADGROUP`, `XAUTOCLAIM` recovery, outbox relay, offer expiration loop, stranded-order reconciliation, and Redis worker heartbeat.
- `public/`: 10 standalone HTML5/CSS3/Vanilla JS pages (`index.html`, `login.html`, `register.html`, `customer.html`, `restaurant.html`, `rider.html`, `admin.html`, `tracking.html`, `support.html`, `demo.html`).
- `scripts/`: `init_db.py`, `bootstrap_admin.py`, `smoke_e2e.py`, `smoke_ai_provider.py`, `verify_browser.py`.

---

## 3. Data Model

```mermaid
erDiagram
    users ||--o{ restaurants : owns
    users ||--o| riders : profile
    users ||--o{ orders : places
    restaurants ||--o{ orders : fulfills
    riders ||--o{ orders : assigned_to
    orders ||--o{ dispatch_offers : receives
    riders ||--o{ dispatch_offers : offered_to
    orders ||--o{ order_assignments : history
    riders ||--o{ order_assignments : assigned

    users {
        uuid id PK
        string email UK
        string password_hash
        enum role "customer|restaurant|rider|admin"
    }
    restaurants {
        uuid id PK
        uuid owner_id FK
        float lat
        float lng
        bool is_open
    }
    riders {
        uuid id PK
        uuid user_id FK
        bool is_online
        int capacity
        int active_orders_count
        float last_lat
        float last_lng
        jsonb route_sequence
    }
    orders {
        uuid id PK
        uuid customer_id FK
        uuid restaurant_id FK
        uuid assigned_rider_id FK
        enum status "PAYMENT_PENDING|PLACED|ACCEPTED|READY|ASSIGNED|PICKED_UP|DELIVERED|CANCELLED"
        string payment_status
        string payment_event_id
        int total_amount_cents
        string idempotency_key
    }
    dispatch_offers {
        uuid id PK
        uuid order_id FK
        uuid rider_id FK
        enum status "PENDING|ACCEPTED|EXPIRED|REJECTED|CANCELLED"
        datetime expires_at
    }
    order_assignments {
        uuid id PK
        uuid order_id FK
        uuid rider_id FK
        bool is_active
        datetime released_at
    }
    idempotency_records {
        uuid id PK
        string idempotency_key
        string route
        string request_hash
        int response_status
        jsonb response_body
    }
    outbox_events {
        uuid id PK
        uuid aggregate_id
        string event_type
        jsonb payload
        enum status "PENDING|PUBLISHED|DEAD_LETTER"
        int attempts
        datetime next_attempt_at
    }
```

---

## 4. Order State Machine & Payment Gating

Public evaluator lifecycle:

`PLACED -> ACCEPTED -> READY -> PICKED_UP -> DELIVERED` (or `CANCELLED` before pickup).

- Orders created with `POST /api/orders` start in `PLACED` with `payment_status = 'PENDING'`. Unpaid orders cannot transition to `ACCEPTED` or `READY`.
- `POST /api/payments/webhook` sets `payment_status = 'SUCCEEDED'` and `confirmed_at` while **keeping `orders.status = 'PLACED'`** (it does not skip restaurant acceptance or trigger dispatch).
- Only an authorized `RESTAURANT` (owner) or `ADMIN` can transition a paid `PLACED` order to `ACCEPTED`, and then `ACCEPTED` to `READY` (which writes the durable `outbox_events` row in the same PostgreSQL transaction).
- **Offer Acceptance Does Not Regress `READY`**: Accepting a rider offer via `POST /api/riders/{id}/offers/{offerId}/accept` updates `dispatch_offers.status = 'ACCEPTED'`, creates an active `order_assignments` row, and sets `orders.assigned_rider_id` without regressing `READY` backward to `ACCEPTED`.

---

## 5. Dispatch Sequence, Concurrency Guarantees & Offer Expiration

1. **Transactional Outbox + Redis Streams**: `orders.status = 'READY'` and `outbox_events` (`PENDING`) commit atomically in PostgreSQL. The worker's `outbox_relay_loop` locks pending rows with `FOR UPDATE SKIP LOCKED` and publishes to Redis Stream `dispatch:orders`.
2. **Database Constraints**:
   - `uq_active_order_assignment`: partial unique index on `order_assignments(order_id) WHERE is_active = true` prevents double assignment.
   - `uq_pending_offer_per_order`: partial unique index on `dispatch_offers(order_id) WHERE status = 'PENDING'` ensures at most one pending offer per order.
   - `ck_rider_active_within_capacity`: `CHECK (active_orders_count >= 0 AND active_orders_count <= capacity)` prevents negative counts and capacity overflow.
3. **Deadlock-Free Lock Acquisition Order**: Every multi-table transaction acquires `SELECT ... FOR UPDATE` locks in strict order: `Order -> DispatchOffer -> OrderAssignment -> Rider` (sorted by `Rider.id` when locking multiple riders), with `.execution_options(populate_existing=True)` to prevent stale SQLAlchemy identity-map reads.
4. **Wall-Clock Offer Expiration (`clock_timestamp()`)**: Inside `accept_offer`, offer expiration (`expires_at <= clock_timestamp()`) is evaluated *after* acquiring row locks. PostgreSQL `now()` returns the transaction start timestamp, whereas `clock_timestamp()` reflects real advancing wall-clock time even if the acceptance transaction waited on a row lock. Expired offers commit cleanup (`EXPIRED`, capacity decrement, new `OutboxEvent`) **before** raising `HTTP 409`.
5. **Capacity Accounting**: Creating a `PENDING` offer increments `riders.active_orders_count += 1`. Accepting that offer keeps the same reserved slot (`+0`). Expiration, cancellation, or delivery decrements `active_orders_count -= 1` exactly once.

---

## 6. Location Scalability, SSE Tracking & ETA

- **Location Ingestion (`POST /api/riders/{id}/location`)**: Validates coordinates, rejects stale out-of-order concurrent pings using server timestamps, pipelines Redis `GEOADD riders:geo`, `SETEX rider:hb:{id}` (60s TTL), and `SETEX rider:loc:{id}`, and throttles PostgreSQL writes to 15s intervals or online-status transitions.
- **Nearest-Rider Filtering**: `GEOSEARCH` candidates are filtered by `rider:hb:{id}` existence so offline/stale riders (>60s) are excluded even while still in the geo set.
- **SSE (`GET /api/orders/{id}/track`)**: Subscribes to Redis Pub/Sub `order:events:{id}` *before* reading and emitting the initial `snapshot` event, sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`, and bounds stream duration (`SSE_MAX_DURATION_SECONDS=45`) with `event: reconnect` for serverless compatibility. Frontend `streamSSE()` uses `fetch` + `ReadableStream` with `Authorization: Bearer <token>` and automatic reconnection.
- **ETA**: Uses Haversine distance with average urban speed (`25 km/h` + pickup buffer) and optional batching route stops. If a `PICKED_UP` order has missing or stale (>60s) rider GPS, `eta_available=False` is returned instead of fabricating an ETA.

---

## 7. Payment Security & Grounded AI Support

- **Payment Webhook (`POST /api/payments/webhook`)**: Verifies `X-Signature: t=UNIX_SECONDS,v1=HEX_HMAC_SHA256` against the raw request body using `hmac.compare_digest`, rejects stale/future timestamps beyond `WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS`, validates integer cents against `order.total_amount_cents`, and rejects duplicate/replayed `event_id`s or second payments on already-paid orders with **HTTP 409 (`PAYMENT_EVENT_REPLAYED`)** without side effects.
- **Demo Payment (`POST /api/demo/orders/{id}/pay`)**: Separately gated by `DEMO_MODE_ENABLED` (default `false`), enforces customer authentication, order ownership, server-controlled `orders.is_demo` eligibility (only synthetic `@eval.tomato.local` orders; ordinary orders are rejected with `403`), rate limiting, and server-side HMAC signing over the authoritative `order.total_amount_cents` without exposing `PAYMENT_WEBHOOK_SECRET` to browser JavaScript.
- **Grounded Groq AI (`POST /api/support/ask`)**: Uses `openai/gpt-oss-20b` via Groq's OpenAI-compatible endpoint (`LLM_MAX_TOOL_ROUNDS=3`) with four read-only ownership-verified tools (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`). An authoritative fact guard prevents the LLM from contradicting backend order status/ETA, and deterministic fallback activates automatically on missing keys, timeouts, or rate limits.

---

## 8. Bonus Features

1. **Redis Sliding-Window Rate Limiting (`app/core/rate_limit.py`)**: Atomic Lua sorted-set script returning `HTTP 429` + `Retry-After`, scoped per actor/IP with configurable `RATE_LIMIT_FAIL_OPEN`.
2. **Route-Aware Batching (`app/services/batching_service.py`, `BATCHING_ENABLED`)**: Evaluates feasible pickup-before-delivery insertion sequences for riders with `capacity > 1` within `BATCHING_MAX_DETOUR_KM` and `BATCHING_MAX_DELAY_MINUTES`, updating `riders.route_sequence` and customer ETAs.
3. **Surge-Aware Assignment (`app/services/surge_service.py`, `SURGE_ENABLED`)**: Computes READY-to-available-slot demand ratio and dynamically expands `GEOSEARCH` radius up to `SURGE_MAX_RADIUS_KM` while preserving nearest-eligible-rider selection.

---

## 9. Architecture Trade-Offs

| Decision | Chosen Approach | Trade-Off |
|---|---|---|
| Application Structure | Modular Monolith (FastAPI + Worker) | Simpler deployment and shared SQLAlchemy models vs independent service scaling |
| Source of Truth | PostgreSQL 16 (`FOR UPDATE` + unique indexes) | Strong ACID guarantees and zero double assignments vs single-DB write ceiling |
| Dispatch Queue | Transactional Outbox + Redis Streams (`XAUTOCLAIM`) | Eliminates PG-to-Redis dual-write loss and supports worker crash recovery vs extra outbox table + relay |
| Live Tracking | Fetch + `ReadableStream` SSE + Redis Pub/Sub | Works over standard HTTP with `Authorization` headers and Vercel-friendly bounded reconnects vs unidirectional server-to-client |
| ETA Calculation | Haversine distance + route-sequence stops | Zero external API latency/cost vs approximate travel times without live traffic |
| Frontend | Static HTML5 / CSS3 / Vanilla JS ES Modules | Zero build step, instant Vercel CDN serving, zero framework overhead vs manual DOM state management |
| Local DB Mode | Local PostgreSQL 14 + Docker Redis | Faster local iteration and direct pgAdmin inspection vs Docker Compose full-stack isolation |
| Future Cloud Hosting | Vercel Hobby + Vercel Daemons + Neon + Upstash | Free-tier compatible with 45s bounded SSE reconnects vs Hobby Daemon CPU-hour quotas (5 hrs/mo) |

---

## 10. Failure & Recovery Behavior & Known Limitations

- **Worker Crash (`SIGKILL`)**: Unacknowledged Redis Stream messages are reclaimed by surviving/restarted workers via `XAUTOCLAIM`; unpublished `outbox_events` are retried with exponential backoff; stranded `READY` orders >10s without offers are recovered by `reconcile_stranded_orders`.
- **Known Limitations**:
  - Haversine ETA does not incorporate live road network or traffic conditions.
  - Groq free-tier rate limits apply to live AI calls (mitigated by automatic deterministic fallback).
  - Public cloud deployment (Vercel + Neon + Upstash) is intentionally postponed and pending.
