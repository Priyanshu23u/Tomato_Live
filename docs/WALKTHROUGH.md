# Tomato Live — Technical Walkthrough & Demo Guide

## 1. How Double Assignment Is Prevented
Two independent layers enforce at most one active assignment per order:
1. **Database Partial Unique Index**: `order_assignments` has `uq_active_order_assignment` on `(order_id) WHERE is_active = true`. Even if two workers race, PostgreSQL rejects a second active insert with `IntegrityError`.
2. **Row-Level Locking**: `offer_order_to_nearest_rider` and `accept_dispatch_offer` acquire `SELECT ... FOR UPDATE` on the `Order` row and check for existing `PENDING` offers (`uq_pending_offer_per_order`) and active `OrderAssignment`s before writing.

## 2. How Rider Capacity Is Reserved and Released
- `riders.active_orders_count` counts **both** `PENDING` offer reservations and active (`ACCEPTED`/`PICKED_UP`) assignments, constrained by `CHECK (active_orders_count >= 0 AND active_orders_count <= capacity)`.
- Creating a `PENDING` offer increments `active_orders_count` by 1.
- Accepting an offer transitions the reservation into an `OrderAssignment` without consuming a second slot.
- Expiring, cancelling, or delivering releases the slot exactly once inside the same transaction (using `.execution_options(populate_existing=True)` on all `FOR UPDATE` queries so SQLAlchemy never reads stale identity-map values).

## 3. What Happens When a Rider Accepts After Timeout
`accept_dispatch_offer` acquires locks in `Order -> DispatchOffer -> Rider` order and compares `offer.expires_at <= clock_timestamp()`. If expired, it marks `offer.status = EXPIRED`, decrements `riders.active_orders_count`, inserts an `OutboxEvent` to re-dispatch the order to the next nearest eligible rider, **commits the cleanup**, and *then* raises `HTTP 409`.

## 4. Why PostgreSQL `clock_timestamp()` Matters
`now()` in PostgreSQL returns the **transaction start time**, not advancing wall-clock time. If an acceptance transaction starts before expiration and blocks on a row lock until after expiration, `now()` would still be `< expires_at` and allow an expired offer to be accepted. `clock_timestamp()` evaluated *after* acquiring all locks provides an exact linearization point.

## 5. How Location Writes Scale
`POST /api/riders/{id}/location` pipelines `GEOADD`, `SETEX rider:hb:{id}` (60s TTL), and `SETEX rider:loc:{id}` in Redis, guards against out-of-order timestamps, and syncs PostgreSQL `riders` only on online-state change, first ping, or every 15 seconds.

## 6. Why the Dispatch Worker Is Asynchronous
Decoupling dispatch from HTTP request handlers keeps order creation and payment webhooks fast (~10–20 ms) and isolates retries, offer expiration, and geo search in horizontally scalable worker processes.

## 7. How the Transactional Outbox Prevents Lost Work
`create_order` (`auto_confirm=True`), `process_payment_webhook`, and `expire_stale_offers` write `OutboxEvent` rows in the **same PostgreSQL transaction** as the state change. If Redis is down or the API crashes before `XADD`, the worker's `outbox_relay_loop` (`FOR UPDATE SKIP LOCKED`) and `reconcile_stranded_orders` recover and publish the event.

## 8. How Duplicate Stream Processing Remains Safe
Every consumer checks `Order.status in (READY, DISPATCHING)` and existing `PENDING` offers / active assignments under `FOR UPDATE` locks, backed by `uq_pending_offer_per_order` and `uq_active_order_assignment`.

## 9. How Payment Replays Are Handled
`POST /api/payments/webhook` verifies `X-Signature: t=...,v1=...` with constant-time HMAC-SHA256 and timestamp window checks, validates `data.amount == order.total_amount_cents`, deduplicates by `event_id` in `idempotency_records`, and ignores distinct `event_id`s if `order.payment_status == "SUCCEEDED"`.

## 10. How AI Support Avoids Inventing Order Status
`POST /api/support/ask` exposes only read-only tools (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`) that enforce customer ownership (`user.id`) and return structured `facts` alongside the answer, with deterministic fallback when LLM credentials are absent or fail.

## 11. How Route-Aware Batching Works (`BATCHING_ENABLED=true`)
For riders with `0 < active_orders_count < capacity`, `evaluate_batch_feasibility` evaluates all pickup-before-delivery insertions into `rider.route_sequence`, allowing a second order only if detour <= `BATCHING_MAX_DETOUR_KM` and delay <= `BATCHING_MAX_DELAY_MINUTES`, and updates `GET /api/orders/{id}/track` ETAs along the batched route.

## 12. How Surge-Aware Assignment Works (`SURGE_ENABLED=true`)
`compute_surge_snapshot` computes `ready_orders / max(available_slots, 1)` and `oldest_waiting_seconds`. When surge is active, dispatch expands `GEOSEARCH` radius up to `SURGE_MAX_RADIUS_KM` (15 km) while keeping nearest-rider selection and FIFO starvation protection.

---

## Quick Swagger / Terminal Demo Sequence
1. Open `http://localhost:8000/docs`.
2. Run the full public HTTP E2E smoke test:
   ```bash
   docker compose exec -T api python scripts/smoke_e2e.py --base-url http://localhost:8000
   ```
