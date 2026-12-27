# Tomato Live — Competition Submission Summary

**GitHub Repository**: `https://github.com/Priyanshu23u/Tomato_Live`  
**Stack**: Python 3.12 · FastAPI · PostgreSQL 16 (Neon) · Redis 7 (Upstash) · SQLAlchemy 2.0 (async) · Alembic · Groq AI · HTML5/CSS3/Vanilla JS

---

## 1. Mandatory Requirements (M1–M7) & Gates (G1–G2)

- **M1 — Auth, Roles, JWT & Errors**: HS256 JWT bearer auth, `bcrypt` hashing, role-based dependencies (`customer`, `rider`, `restaurant`, `admin`), admin self-registration blocked (`403`), and bulk evaluation actor provisioning (`POST /api/eval/actors`, disabled by default outside evaluation via `EVAL_HOOK_ENABLED`).
- **M2 — Order State Machine & Idempotent Creation**: `POST /api/orders` requires `Idempotency-Key` (SHA-256 request hash check in `idempotency_records`), returns `id`, `status`, and `total`, and enforces legal state transitions (`POST /api/orders/{id}/status`).
- **M3 — Rider Location Ingestion & 60s Offline Detection**: `POST /api/riders/{id}/location` pipelines Redis `GEOADD`, `SETEX rider:hb:{id}` (60s TTL), and `rider:loc:{id}`, guards against out-of-order concurrent pings, and throttles PostgreSQL writes to 15s/state-change.
- **M4 — Async Nearest-Rider Dispatch, 30s Offers & Capacity**: Redis Streams consumer group (`dispatch_workers`) with transactional outbox (`outbox_events`), `XAUTOCLAIM` crash recovery, stranded-order reconciliation, `Order -> DispatchOffer -> OrderAssignment -> Rider` lock order, `.execution_options(populate_existing=True)` on all `FOR UPDATE` queries, `clock_timestamp()` wall-clock expiration checks, partial unique indexes (`uq_active_order_assignment`, `uq_pending_offer_per_order`), and `CHECK (active_orders_count >= 0 AND active_orders_count <= capacity)`. Accepting an offer sets `offer.status = ACCEPTED` without regressing a `READY` order backward.
- **M5 — Live SSE Tracking & Dynamic ETA**: `GET /api/orders/{id}/track` subscribes to Redis Pub/Sub *before* emitting the initial `snapshot`, sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`, bounds stream duration (`SSE_MAX_DURATION_SECONDS=45` with `event: reconnect` for Vercel Hobby compatibility), and computes Haversine ETA (without fabricating `PICKED_UP` ETAs when rider GPS is missing or stale).
- **M6 — Signed Payment Webhook & Payment-Gated Acceptance**: `POST /api/payments/webhook` verifies `X-Signature: t=UNIX_SECONDS,v1=HEX_HMAC_SHA256` with constant-time comparison, timestamp replay window, amount matching, and duplicate payment protection (`PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test` for evaluation). Unpaid orders cannot transition to `ACCEPTED`.
- **M7 — Grounded AI Support (Groq)**: `POST /api/support/ask` executes read-only backend tools (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`) with strict customer ownership checks, authoritative fact verification, Groq OpenAI-compatible multi-round tool calling (`openai/gpt-oss-20b`, mock-verified), and deterministic fallback. *(Live external Groq call pending user-supplied `LLM_API_KEY` from `https://console.groq.com/keys`.)*
- **G1 — Dispatch Race Integration Tests**: **31 automated tests passing** against real PostgreSQL 16 and Redis 7, including deterministic lock-wait wall-clock expiration, 50 concurrent idempotent orders, 100 orders vs 1 rider capacity 2, simultaneous offer acceptance, repeated delivery, Redis outage outbox recovery, Neon URL normalization, and frontend/Vercel entrypoint checks.
- **G2 — Simulator**: `simulator/run_sim.py` verified in an isolated Docker Compose project (`tomato_bench`) across 4 scenarios:
  - **Standard (100 riders, 300 orders, capacity 2, 120s creation window, 5s GPS pings)**: `300/300` delivered in `123.64s`, `23,765` requests (`0` errors), `18.21 req/s` periodic GPS, `ready_to_assigned p50 350.00 ms / p95 652.19 ms`, `0` double assignments, `0` capacity violations, `200/200` capacity slots freed.
  - **Adversarial**: `60/60` delivered (`10` ignored offers expired and re-dispatched), `0` violations.
  - **Abrupt `SIGKILL` Worker Crash**: `40/40` delivered, `0` errors, `0` violations.
  - **Bonus**: `50/50` delivered, `0` errors, `0` violations.

---

## 2. Implemented Bonus Features & Frontend
1. **Redis Sliding-Window Rate Limiting** (`app/core/rate_limit.py`): Atomic Lua script returning `HTTP 429` + `Retry-After` per actor/IP with configurable fail-open behavior.
2. **Route-Aware Batching** (`app/services/batching_service.py`, `BATCHING_ENABLED`): Evaluates pickup-before-delivery insertions within detour/delay thresholds and updates batched customer ETAs in `GET /api/orders/{id}/track`.
3. **Surge-Aware Assignment** (`app/services/surge_service.py`, `SURGE_ENABLED`, `GET /api/dispatch/surge`): Expands `GEOSEARCH` radius up to `SURGE_MAX_RADIUS_KM` when demand-to-capacity ratio rises while preserving nearest-rider selection.
4. **Vanilla JS Frontend (`public/`)**: 10 responsive HTML5/CSS3/ES-module pages with Bootstrap 5, Leaflet maps, Chart.js analytics, Fetch+`ReadableStream` authenticated SSE client, and interactive 5-step evaluator demo (`demo.html`).

---

## 3. Evaluator Instructions
```bash
# Local Docker Compose evaluation
cp .env.example .env
docker compose up -d --build
docker compose exec -T api python scripts/smoke_e2e.py --base-url http://localhost:8000
docker compose exec -T api pytest -v
```
For Vercel + Neon + Upstash + Groq deployment instructions, see [DEPLOYMENT_STATUS.md](DEPLOYMENT_STATUS.md) and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
