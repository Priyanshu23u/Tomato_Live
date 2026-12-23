# Tomato Live — Implementation Tasks

## Phase 1: Project Initialization
- [x] Initialize Git repository (`main` branch)
- [x] Create `pyproject.toml`, `requirements.txt`, `.gitignore`, `.env.example`

## Phase 2: Architecture & Planning
- [x] Write `docs/ARCHITECTURE.md`
- [x] Maintain `TASKS.md` across all phases

## Phase 3: Core Infrastructure & Database
- [x] Implement `app/config.py`, `app/logging_config.py`, `app/database.py`, `app/redis_client.py`
- [x] Define SQLAlchemy models (`User`, `Restaurant`, `Rider`, `Order`, `DispatchOffer`, `OrderAssignment`, `IdempotencyRecord`)
- [x] Configure Alembic and create initial migration (`0001_initial_schema.py`)

## Phase 4: Auth, Actors, Orders & Webhooks
- [x] Implement JWT authentication and role-based authorization (`customer`, `rider`, `restaurant`, `admin`)
- [x] Implement evaluation actor provisioning endpoints (`/api/v1/actors/...`)
- [x] Implement order creation with `Idempotency-Key` support and state machine transitions
- [x] Implement HMAC-SHA256 signed payment webhooks (`/api/v1/webhooks/payment`)

## Phase 5: Rider Geo & Asynchronous Dispatch Worker
- [x] Implement rider location ingestion, Redis GEO updates, and heartbeat TTL offline detection
- [x] Implement Redis Streams dispatch queue (`dispatch:orders`) with consumer group
- [x] Implement concurrency-safe transactional capacity reservation (`SELECT ... FOR UPDATE`, atomic capacity check, unique active order assignment constraint)
- [x] Implement offer acceptance, expiration, and retry/DLQ handling
- [x] Implement worker health check and graceful restart/recovery (`XAUTOCLAIM` for pending messages)

## Phase 6: SSE Live Tracking, ETA & AI Support
- [x] Implement dynamic ETA calculation (Haversine + speed + prep buffer)
- [x] Implement SSE live tracking stream (`/api/v1/orders/{order_id}/events`) backed by Redis Pub/Sub
- [x] Implement grounded AI support (`/api/v1/support/chat`) with backend tool calling and deterministic fallback

## Phase 7: Docker, Tests & Simulator
- [x] Create `Dockerfile` and `docker-compose.yml` (API, Worker, PostgreSQL, Redis, healthchecks)
- [x] Write unit, integration, and concurrency tests
- [x] Build simulator (`simulator/run_sim.py`) supporting 200/300 orders, 100 moving riders, capacity 2, 120s workload, and full violation/latency metrics

## Phase 8: Verification, Benchmarking & Optimization
- [x] Start Docker Compose stack and run Alembic migrations
- [x] Run full test suite (`pytest`) and resolve any failures
- [x] Execute 100-rider / 300-order / capacity-2 / 120s simulator benchmark
- [x] Inspect logs, DB queries, and Redis queue metrics; verify worker healthcheck and restart recovery
- [x] Verify SSE streaming, env config, and production Docker setup

## Phase 9: Final Documentation & CI
- [x] Complete `README.md` with actual measured results and reproducible commands
- [x] Complete `docs/API.md`, `docs/DEPLOYMENT.md`, `docs/SUBMISSION_CHECKLIST.md`
- [x] Add `.github/workflows/ci.yml`
- [x] Run `ruff check`, `ruff format --check`, and final `pytest`
