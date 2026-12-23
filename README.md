# Tomato Live

Real-time food delivery dispatch, live tracking, and grounded AI support backend built with **FastAPI**, **PostgreSQL 16**, **Redis 7**, **SQLAlchemy 2.0 (async)**, and **Alembic**.

## Key Features
- **JWT Authentication & RBAC**: Role-based access control (`customer`, `rider`, `restaurant`, `admin`) plus idempotent evaluation actor provisioning (`/api/v1/actors/*`).
- **Order Lifecycle & Idempotency**: State-machine-enforced order transitions, `Idempotency-Key` persistence in PostgreSQL, and HMAC-SHA256 signed payment webhooks (`/api/v1/webhooks/payment`).
- **Rider Geo & Offline Detection**: Real-time GPS ingestion (`POST /api/v1/riders/location`) backed by Redis `GEOADD`/`GEOSEARCH` and TTL heartbeat keys (`rider:hb:{id}`).
- **Concurrency-Safe Async Dispatch Worker**: Redis Streams consumer group (`dispatch:orders`) with `XAUTOCLAIM` crash recovery, `SELECT ... FOR UPDATE` + `SKIP LOCKED` transactional rider capacity reservation, offer expiration, and DLQ handling.
- **SSE Live Tracking & Dynamic ETA**: `GET /api/v1/orders/{order_id}/events` streams live status and rider coordinates over Redis Pub/Sub alongside Haversine dynamic ETA calculation.
- **Grounded AI Support**: `POST /api/v1/support/chat` executes live backend tools (`get_order_status`, `get_order_eta`, `check_cancel_eligibility`, `request_order_cancel`) with deterministic fallback when no external LLM key is configured.

## Quick Start (Docker Compose)

1. Copy environment configuration:
   ```bash
   cp .env.example .env
   ```
2. Build and start PostgreSQL, Redis, Alembic migrations, API, and Dispatch Worker:
   ```bash
   docker compose up -d --build
   ```
3. Verify all services are healthy:
   ```bash
   docker compose ps
   curl -fsS http://localhost:8000/health
   ```

## Reproducible Test & Lint Commands

Run the full unit, integration, and concurrency test suite against real PostgreSQL and Redis:
```bash
docker compose exec -T api pytest -v
```

Run linting and formatting checks:
```bash
docker compose exec -T api ruff check .
docker compose exec -T api ruff format --check .
```

## Measured Benchmark Results (100 Riders, 300 Orders, Capacity 2, 120s Workload)

Command executed against the running Docker Compose stack:
```bash
docker compose exec -T api python -m simulator.run_sim --base-url http://localhost:8000 --riders 100 --orders 300 --capacity 2 --duration 120
```

Actual measured results:
- **Workload**: 100 moving riders, 300 orders, rider capacity `2`, 120s target window (completed in `93.67s`)
- **Total HTTP Requests**: `7,326` (`0` failed, **API Error Rate: `0.0%`**)
- **Location Ingestion Throughput**: `5,545` location updates (`59.2 req/s`)
- **Order Completion**: `300 / 300` created, `300 / 300` assigned, `300 / 300` delivered (**`100.0%`**)
- **Dispatch Latency (`assigned_at - confirmed_at`)**:
  - `min`: `8.12 ms`
  - `avg`: `13.72 ms`
  - `p50`: `12.45 ms`
  - `p95`: `19.35 ms`
  - `p99`: `24.45 ms`
  - `max`: `216.02 ms`
- **Correctness Invariants**:
  - **Double Assignment Violations**: `0`
  - **Rider Capacity Violations**: `0`

## Documentation
- [Architecture](docs/ARCHITECTURE.md)
- [API Reference](docs/API.md)
- [Deployment Guide](docs/DEPLOYMENT.md)
- [Submission Checklist](docs/SUBMISSION_CHECKLIST.md)
- [Implementation Tasks](TASKS.md)
