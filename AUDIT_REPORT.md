# Tomato Live — Independent Technical Audit Report

**Audit Date**: 2026-12-24  
**Scope**: Full codebase, Alembic migrations, Docker Compose, Redis Streams worker, security, SSE, AI support, simulator, and documentation.

---

## 1. Verified Baseline Functionality
- FastAPI application (`app/main.py`) with PostgreSQL 16 (`asyncpg` + `psycopg2-binary` for Alembic) and Redis 7 (`redis.asyncio`).
- Alembic migration `0001_initial_schema.py` with `CheckConstraint` (`ck_rider_active_within_capacity`) and partial unique index (`uq_active_order_assignment`).
- JWT authentication (`PyJWT`) and `bcrypt` password hashing.
- Idempotency key persistence (`idempotency_records` table).
- Redis `GEOADD`/`GEOSEARCH` rider indexing and Redis Pub/Sub SSE streaming.
- 16 existing tests + Ruff lint/format checks passing in the baseline commit (`5bb3bb4`).

---

## 2. Findings by Severity

### CRITICAL
1. **Evaluator API Contract Mismatches**
   - Routes were mounted only under `/api/v1/...` with different paths and payload schemas than the evaluator specification:
     - `POST /api/orders` (must require `Idempotency-Key` and return `id`, `status`, `total`).
     - `POST /api/orders/{id}/status` (missing).
     - `POST /api/riders/{id}/location` (existing was `POST /api/v1/riders/location`).
     - `POST /api/riders/{id}/offers/{offerId}/accept` & `GET /api/riders/{id}/offers` (missing `GET` endpoint; `accept` was under `/api/v1/dispatch/offers/{offer_id}/accept`).
     - `GET /api/orders/{id}/track` (existing was `/api/v1/orders/{order_id}/events`).
     - `POST /api/payments/webhook` (existing was `/api/v1/webhooks/payment` with different payload & header format).
     - `POST /api/support/ask` (existing was `/api/v1/support/chat`).
     - `POST /api/eval/actors` (existing had 3 separate `/api/v1/actors/*` endpoints instead of the bulk `{riders, restaurants, customers, near, rider_capacity}` contract).
2. **PostgreSQL-to-Redis Dual-Write Gap**
   - `order_service.py` commits `DISPATCHING` in PostgreSQL and then calls `redis.xadd(...)`. If the API crashes or Redis is temporarily unavailable between DB commit and `XADD`, the order is stranded permanently (`XAUTOCLAIM` cannot recover an unpublished message).
   - **Remediation**: Implement a PostgreSQL **Transactional Outbox** (`outbox_events` table) + async outbox relay + `READY`/`DISPATCHING` order reconciliation.
3. **Dispatch Offer Lifecycle & Capacity Reservation Bypass**
   - `dispatch_worker.py` calls `assign_order_transactionally`, which immediately marks orders `ASSIGNED` without creating a `DispatchOffer` (`PENDING`), bypassing rider offer acceptance (`GET /offers`, `POST /offers/{offerId}/accept`), offer expiration advancement to the next rider, and pending-offer capacity reservation.
   - Missing partial unique index on `dispatch_offers(order_id) WHERE status = 'PENDING'` to guarantee at most one pending offer per order at the database level.
   - `accept_dispatch_offer` updates `offer.status = EXPIRED` and calls `await db.commit()` *only* if expired—safe there, but needs explicit `DB_NOW()` check after locking and must never roll back cleanup on `409 Conflict`.
4. **Payment Webhook Security & Format**
   - `webhooks.py` expected `X-Signature: sha256=<hex>` instead of `X-Signature: t=UNIX_SECONDS,v1=HEX_HMAC_SHA256`.
   - Missing timestamp replay window validation (reject stale or unreasonably future timestamps).
   - Missing payment amount verification (`data.amount == order.total`), integer/cents precision guarantees, and protection against duplicate payment side effects across different `event_id`s for the same order.
   - `PAYMENT_WEBHOOK_SECRET` in `.env.example` / `docker-compose.yml` did not default to `whsec_aiopen_r2_test` for evaluation.

### HIGH
5. **Rider Offline Detection & Location Freshness**
   - `RIDER_HEARTBEAT_TTL_SECONDS` defaulted to `30` instead of `60` seconds.
   - `update_rider_location` lacked server-timestamp monotonicity checks (concurrent pings could regress `last_seen_at`), and wrote to PostgreSQL on every ping even when only coordinates/heartbeat changed.
   - Stale Redis GEO members were not periodically pruned (`ZREM` when heartbeat expired).
6. **Grounded AI Support Read-Only Tooling & Ownership**
   - `support_service.py` included a mutating `request_order_cancel` tool instead of the required read-only tools (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`).
   - Response lacked structured `facts` alongside the customer-friendly `answer`.
7. **Redis Persistence**
   - `docker-compose.yml` ran `redis:7-alpine` without `--appendonly yes`, risking stream/geo loss on container restart.
8. **Simulator & Benchmark Methodology**
   - `simulator/run_sim.py` sent rider pings every `1.2–2.2s` (producing `59.2 req/s` instead of `~20 req/s` for 5s pings), finished creating 300 orders in ~60s and exited at `93.67s` instead of a sustained `120s` creation window + drain monitoring.
   - Did not test offer acceptance, intentional offer timeouts, riders going offline/online, worker crash recovery, or bonus features.

### MEDIUM
9. **Missing Bonus Features**: Redis sliding-window/token-bucket rate limiting (`429` + `Retry-After`), route-aware batching (`BATCHING_ENABLED`), and surge-aware dispatch (`SURGE_ENABLED`) were not implemented.
10. **Adversarial Concurrency & Recovery Test Coverage**: Baseline had 1 concurrency test; lacked tests for 50 concurrent idempotent order creations, lock-wait offer expiration, outbox crash recovery, Redis outage recovery, and cancellation/expiration races.

### LOW
11. **Documentation & Benchmarks**: `BENCHMARKS.md` and technical walkthrough were missing, and `README.md` / `API.md` referenced `/api/v1/...` routes rather than the evaluator `/api/...` contract.
