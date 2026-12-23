# Tomato Live — System Architecture

## 1. Overview
**Tomato Live** is a real-time food delivery dispatch, live tracking, and grounded AI support backend built with **FastAPI**, **PostgreSQL**, **Redis**, **SQLAlchemy 2.0 (async)**, and **Alembic**.

The system is designed around strict correctness guarantees under high concurrency:
- **Zero double-assignment**: An order can have at most one active assignment (`UNIQUE` partial index on `order_assignments(order_id) WHERE is_active = true`).
- **Zero rider capacity violations**: A rider's active assignments never exceed `capacity` (default `2`), enforced transactionally via `SELECT ... FOR UPDATE` row-level locking on the `riders` row and atomic `active_orders_count` checks.
- **Idempotent order creation & payment webhooks**: `Idempotency-Key` header persistence and HMAC-SHA256 webhook signature verification prevent duplicate orders or state corruption on retries.

## 2. High-Level Components

```
+------------------+       HTTP / SSE        +-----------------------+
| Clients /        | ----------------------> | FastAPI API Server    |
| Simulator        | <---------------------- | (uvicorn, asyncpg)    |
+------------------+                         +-----------+-----------+
                                                         |
                 +---------------------------------------+---------------------------------------+
                 |                                       |                                       |
                 v                                       v                                       v
+--------------------------------+      +--------------------------------+      +--------------------------------+
| PostgreSQL 16                  |      | Redis 7                        |      | Dispatch Worker                |
| - Users, Restaurants, Riders   |      | - GEO: riders:geo              |      | - Redis Streams consumer group |
| - Orders & State History       |      | - Heartbeat: rider:hb:{id}     |      | - XAUTOCLAIM crash recovery    |
| - OrderAssignments (partial    |      | - Stream: dispatch:orders      |      | - Transactional DB reservation |
|   unique index)                |      | - Pub/Sub: order:events:{id}   |      | - Offer TTL & retry loop       |
| - IdempotencyRecords           |      +--------------------------------+      +--------------------------------+
+--------------------------------+
```

## 3. Core Flows

### 3.1 Order Lifecycle & Idempotency
1. Customer (or evaluation actor) sends `POST /api/v1/orders` with optional `Idempotency-Key`.
2. If the key was previously processed for the same endpoint/user, the stored response is returned immediately.
3. Order starts in `PAYMENT_PENDING` (or `CREATED` -> `PAYMENT_PENDING`).
4. Payment provider sends `POST /api/v1/webhooks/payment` with `X-Signature` (HMAC-SHA256 over raw body).
5. On `payment_succeeded`, order transitions to `CONFIRMED` -> `DISPATCHING` and is enqueued into Redis Stream `dispatch:orders`.

### 3.2 Rider Location Ingestion & Offline Detection
1. Riders send `POST /api/v1/riders/location` with `(lat, lng)`.
2. API updates Redis GEO (`GEOADD riders:geo lng lat rider_id`) and sets a heartbeat key (`SETEX rider:hb:{id} TTL 1`), and updates `riders` table (`last_lat`, `last_lng`, `last_seen_at`, `is_online=true`).
3. A rider is considered dispatch-eligible only if `is_online=true`, `rider:hb:{id}` exists in Redis (or `last_seen_at` within TTL), and `active_orders_count < capacity`.

### 3.3 Asynchronous Dispatch & Concurrency Guarantees
1. Dispatch worker consumes from Redis Stream `dispatch:orders` using a consumer group (`dispatch_workers`).
2. On startup and periodically, the worker runs `XAUTOCLAIM` to recover unacknowledged messages from crashed workers.
3. For an order in `DISPATCHING`:
   - Worker queries Redis `GEOSEARCH` around the restaurant's `(lat, lng)` within `DISPATCH_SEARCH_RADIUS_KM`.
   - Filters candidates with active heartbeat keys.
   - Opens a PostgreSQL transaction:
     - Locks the `orders` row (`SELECT ... FOR UPDATE`). Verifies status is `DISPATCHING` and no active `OrderAssignment` exists.
     - Locks the candidate `riders` row (`SELECT ... FOR UPDATE NOWAIT` or `FOR UPDATE`). Verifies `is_online=true` and `active_orders_count < capacity`.
     - Either creates a `DispatchOffer` (if manual accept flow) or directly reserves capacity & creates an active `OrderAssignment` (for auto-dispatch / fast-accept mode) while incrementing `riders.active_orders_count` atomically and transitioning order to `ASSIGNED`.
   - Publishes an event to Redis Pub/Sub `order:events:{order_id}` for SSE subscribers.
4. When a rider picks up (`PICKED_UP`) and delivers (`DELIVERED`) the order, `OrderAssignment.is_active` becomes `false` and `riders.active_orders_count` is decremented atomically inside the transaction.

### 3.4 SSE Live Tracking & Dynamic ETA
- `GET /api/v1/orders/{order_id}/events` opens a `text/event-stream` response.
- Emits an initial snapshot (current status, rider location, dynamic ETA) and then streams real-time updates from Redis Pub/Sub `order:events:{order_id}` with periodic heartbeats.
- Dynamic ETA uses Haversine distance (rider -> restaurant -> customer, or rider -> customer once `PICKED_UP`) divided by effective speed (km/h) plus a preparation buffer when `CONFIRMED`/`DISPATCHING`/`ASSIGNED`.

### 3.5 Grounded AI Support
- `POST /api/v1/support/chat` accepts a customer question and optional `order_id`.
- Uses a structured tool-calling layer (`get_order_status`, `get_order_eta`, `check_cancel_eligibility`, `request_order_cancel`) backed directly by PostgreSQL/Redis services.
- If `LLM_API_KEY` is configured, it invokes the LLM with tool definitions; otherwise (and on any LLM error), it runs a deterministic intent-and-tool-calling engine that always grounds responses in live database state.
