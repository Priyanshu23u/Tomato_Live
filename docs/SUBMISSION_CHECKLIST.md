# Tomato Live — Competition Submission Checklist

- [x] **Real PostgreSQL & Redis Stack**: Docker Compose configured with `postgres:16-alpine`, `redis:7-alpine`, `migrate`, `api`, and `worker`.
- [x] **Database Migrations**: Alembic `0001_initial_schema` with `CheckConstraint` on rider capacity and partial `UNIQUE` index (`uq_active_order_assignment`) preventing double assignment.
- [x] **Authentication & RBAC**: JWT bearer auth + role-based access control + evaluation actor endpoints.
- [x] **Order Management & Webhooks**: State machine validation, `Idempotency-Key` persistence, and HMAC-SHA256 payment webhook verification.
- [x] **Rider Geo & Offline Detection**: Redis `GEOADD`/`GEOSEARCH` + heartbeat TTL expiration.
- [x] **Async Dispatch Worker**: Redis Streams consumer group, `XAUTOCLAIM` crash recovery, `SELECT ... FOR UPDATE` + `SKIP LOCKED` transactional assignment.
- [x] **SSE Live Tracking & Dynamic ETA**: Redis Pub/Sub-backed `text/event-stream` with Haversine dynamic ETA.
- [x] **Grounded AI Support**: Live DB tool calling with deterministic fallback.
- [x] **120s Simulator Benchmark (100 riders, 300 orders, capacity 2)**: Executed and verified with `0` double-assignment violations, `0` capacity violations, `0.0%` API error rate, and `100.0%` completion.
- [x] **Health Checks & Worker Restart Recovery**: Verified `docker compose ps` `(healthy)` across all 4 services and `docker compose restart worker` recovery.
- [x] **Tests, Linting & Formatting**: `pytest`, `ruff check`, and `ruff format --check` all passing.
- [x] **README Updated**: Actual measured results and reproducible commands documented.
