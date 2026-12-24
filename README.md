# Tomato Live

Production-hardened real-time food delivery dispatch, live SSE tracking, and grounded AI support backend built with **FastAPI**, **PostgreSQL 16**, **Redis 7**, **SQLAlchemy 2.0 (async)**, and **Alembic**.

## Core Capabilities
- **Evaluator-Compliant REST & SSE Contracts (`/api/*`) + Swagger UI (`/docs`)**:
  - `POST /api/eval/actors` — Bulk actor provisioning (`riders`, `restaurants`, `customers`, `near`, `rider_capacity`).
  - `POST /api/orders` — Requires `Idempotency-Key`; returns `id`, `status`, and `total`.
  - `POST /api/orders/{id}/status` & `GET /api/orders/{id}` — State-machine-enforced order transitions.
  - `POST /api/payments/webhook` — Timestamped HMAC-SHA256 (`X-Signature: t=UNIX_SECONDS,v1=HEX_HMAC_SHA256`) with replay window, amount check, and `PAYMENT_WEBHOOK_SECRET` verification.
  - `POST /api/riders/{id}/location` — Server-timestamp-guarded GPS ingestion, Redis `GEOADD`/`GEOSEARCH`, and 60s heartbeat TTL.
  - `GET /api/riders/{id}/offers` & `POST /api/riders/{id}/offers/{offerId}/accept` — Offer-based dispatch with transactional capacity reservation and DB wall-clock expiration.
  - `GET /api/orders/{id}/track` — SSE (`text/event-stream`) live tracking with Redis Pub/Sub and Haversine dynamic ETA.
  - `POST /api/support/ask` — Grounded AI support with read-only backend tool calling (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`) and deterministic fallback.
- **Transactional Outbox & Redis Streams**: `READY` orders persist an `OutboxEvent` in the same PostgreSQL transaction; an asynchronous outbox relay publishes to Redis Streams (`dispatch:orders`), backed by `XAUTOCLAIM` crash recovery, stranded-order reconciliation, and Redis AOF persistence (`--appendonly yes`).
- **Bonus Features**:
  1. **Redis Sliding-Window Rate Limiting** (`HTTP 429` + `Retry-After`, configurable per actor/IP, fail-open configurable).
  2. **Route-Aware Batching** (`BATCHING_ENABLED=true`) respecting pickup-before-delivery and detour/delay thresholds.
  3. **Surge-Aware Dispatch** (`SURGE_ENABLED=true`, `GET /api/dispatch/surge`) expanding search radius when demand-to-capacity ratio rises.

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up -d --build
docker compose ps
curl -fsS http://localhost:8000/health
```

## Reproducible Test, Lint & Benchmark Commands

```bash
# Full unit, integration, adversarial concurrency & bonus test suite (25 tests)
docker compose exec -T api pytest -v

# Ruff linting and formatting checks
docker compose exec -T api ruff check .
docker compose exec -T api ruff format --check .

# 120-second standard simulator (100 riders, 300 orders, capacity 2, 5s GPS pings)
docker compose exec -T api python -m simulator.run_sim --base-url http://localhost:8000 --scenario standard --riders 100 --orders 300 --capacity 2 --duration 120 --ping-interval 5.0
```

## Measured Benchmark Highlights (Standard 120s Run)
See [BENCHMARKS.md](BENCHMARKS.md) for all 4 scenarios (`standard`, `adversarial`, `recovery`, `bonus`).
- **Duration**: `119.63s` creation + `1.0s` drain (`120.63s` total)
- **HTTP Requests**: `23,093` (`0` unexpected errors, `0.0%` error rate)
- **Periodic GPS Throughput**: `2,186` pings (`18.12 req/s` across 100 riders at 5s interval)
- **End-to-End Dispatch Latency (`READY` -> `ACCEPTED`)**: `p50: 372.80 ms`, `p95: 713.38 ms`
- **PostgreSQL Invariants**: `0` double assignments, `0` duplicate pending offers, `0` rider capacity violations

## Documentation
- [Independent Audit Report](AUDIT_REPORT.md)
- [Benchmarks & Invariants](BENCHMARKS.md)
- [Architecture](docs/ARCHITECTURE.md)
- [API Reference](docs/API.md)
- [Deployment Guide](docs/DEPLOYMENT.md)
- [Submission Checklist](docs/SUBMISSION_CHECKLIST.md)
- [Implementation Tasks](TASKS.md)
