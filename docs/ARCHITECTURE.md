# Tomato Live — System Architecture

## 1. Overview
**Tomato Live** is a concurrency-safe real-time food delivery dispatch, live SSE tracking, and grounded AI support backend built with **FastAPI**, **PostgreSQL 16**, **Redis 7**, **SQLAlchemy 2.0 (async)**, and **Alembic**.

## 2. Database Constraints & Lock Ordering
- **Zero Double Assignment**: Partial unique index `uq_active_order_assignment` on `order_assignments(order_id) WHERE is_active = true`.
- **At Most One Pending Offer Per Order**: Partial unique index `uq_pending_offer_per_order` on `dispatch_offers(order_id) WHERE status = 'PENDING'`.
- **Zero Rider Capacity Violations**: `CheckConstraint("active_orders_count >= 0 AND active_orders_count <= capacity")` (`ck_rider_active_within_capacity`).
- **Deadlock-Free Lock Acquisition Order**: Every multi-table transaction acquires row locks (`SELECT ... FOR UPDATE`) in strict order: `Order -> DispatchOffer -> OrderAssignment -> Rider` (sorted by `Rider.id` when locking multiple riders).

## 3. Transactional Outbox & Redis Streams Reliability
1. When an order becomes `READY` (via `POST /api/payments/webhook` or `auto_confirm=True`), PostgreSQL commits both `orders.status = 'READY'` and an `outbox_events` row (`status = 'PENDING'`) in the **same atomic transaction**.
2. An asynchronous outbox relay (`outbox_relay_loop` in the worker, plus best-effort inline relay) locks `PENDING` rows with `FOR UPDATE SKIP LOCKED` and publishes to Redis Stream `dispatch:orders`.
3. Workers consume `dispatch:orders` via consumer group `dispatch_workers`, run `XAUTOCLAIM` to recover unacknowledged messages from crashed workers, and run `reconcile_stranded_orders` as a safety net for `READY` orders >10s old without offers or assignments.
4. Redis runs with `--appendonly yes` (AOF persistence), and stream entries are never trimmed before acknowledgment.

## 4. Offer-Based Dispatch & Capacity Reservation
1. Worker queries Redis `GEOSEARCH` (`riders:geo`), filters by 60s server-timestamp heartbeat (`rider:hb:{id}`), excludes riders who already had an expired/rejected offer for the order, and optionally evaluates **Route-Aware Batching** (`BATCHING_ENABLED`) and **Surge-Aware Radius Expansion** (`SURGE_ENABLED`).
2. Worker reserves capacity (`riders.active_orders_count += 1`) and inserts a `PENDING` `DispatchOffer` (`expires_at = DB_NOW + TTL`).
3. On `POST /api/riders/{id}/offers/{offerId}/accept`, DB wall-clock `expires_at > now()` is checked *after* acquiring `FOR UPDATE` locks. Expired offers commit cleanup (`EXPIRED`, capacity release, new `OutboxEvent`) **before** raising `HTTP 409`.
4. `expire_stale_offers` periodically expires timed-out offers, releases capacity, and re-enqueues the order for the next nearest eligible rider.

## 5. SSE Tracking, ETA & Grounded AI Support
- `GET /api/orders/{id}/track` subscribes to Redis Pub/Sub *before* emitting the initial `snapshot` event to prevent missed transitions, sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`, and uses Haversine ETA (returning `eta_available=False` rather than fabricating ETA when `PICKED_UP` rider GPS is missing or stale >60s).
- `POST /api/support/ask` uses read-only tools (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`) with strict customer ownership validation and deterministic fallback.
