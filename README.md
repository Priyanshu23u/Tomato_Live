# Tomato Live

Production-hardened real-time food delivery dispatch, live SSE tracking, and grounded AI support backend built with **FastAPI**, **PostgreSQL 16**, **Redis 7**, **SQLAlchemy 2.0 (async)**, and **Alembic**.

## Architecture

```
Clients / Simulator
   │ HTTP / SSE
   ▼
FastAPI API (uvicorn) ──► PostgreSQL 16 (Orders, Riders, Outbox, Partial Unique Indexes)
   │                             ▲
   │ Redis Pub/Sub / GEO         │ Outbox Relay + FOR UPDATE SKIP LOCKED + clock_timestamp()
   ▼                             ▼
Redis 7 (AOF) ◄────────── Dispatch Worker (Redis Streams + XAUTOCLAIM + Offer TTL=30s)
```

## Key Features
- **Evaluator Contracts (`/api/*` & `/docs`)**: Bulk actor provisioning (`POST /api/eval/actors`), idempotent orders (`POST /api/orders`), state machine (`POST /api/orders/{id}/status`), rider location & offers (`POST /api/riders/{id}/location`, `GET /api/riders/{id}/offers`, `POST /api/riders/{id}/offers/{offerId}/accept`), SSE tracking (`GET /api/orders/{id}/track`), signed webhooks (`POST /api/payments/webhook`), and grounded AI support (`POST /api/support/ask`).
- **Concurrency & Reliability**: Partial unique indexes (`uq_active_order_assignment`, `uq_pending_offer_per_order`), `ck_rider_active_within_capacity`, deadlock-free `Order -> DispatchOffer -> OrderAssignment -> Rider` lock order, `clock_timestamp()` wall-clock expiration, transactional outbox + `XAUTOCLAIM` + reconciliation.
- **Bonus Features**: Redis sliding-window rate limiting (`429` + `Retry-After`), route-aware batching (`BATCHING_ENABLED`), and surge-aware assignment (`SURGE_ENABLED`, `GET /api/dispatch/surge`).

## Quick Start & Reproducible Verification

```bash
cp .env.example .env
docker compose up -d --build
docker compose exec -T api pytest -v
docker compose exec -T api ruff check .
docker compose exec -T api ruff format --check .
docker compose exec -T api python scripts/smoke_e2e.py --base-url http://localhost:8000
```

## Isolated Benchmark Highlights (100 Riders, 300 Orders, Capacity 2, 120s)
See [BENCHMARKS.md](BENCHMARKS.md) for all 4 isolated scenarios (`standard`, `adversarial`, `SIGKILL` recovery, `bonus`).
- **Completion**: `300 / 300` (`100.0%`) delivered in `123.64s` (`119.62s` creation + `4.0s` drain)
- **Throughput & Errors**: `23,765` HTTP requests (`0` errors), `2,251` periodic 5s GPS pings (`18.21 req/s`)
- **Latency**: `ready_to_first_offer` `p50 333.36 ms / p95 616.95 ms`; `ready_to_assigned` `p50 350.00 ms / p95 652.19 ms`
- **Invariants**: `0` double assignments, `0` capacity violations, `200/200` slots freed

## Documentation
- [Competition Submission Summary](SUBMISSION.md)
- [Deployment & Live AI Status](DEPLOYMENT_STATUS.md)
- [Final Verification & Traceability Matrix (M1–M7, G1–G2)](FINAL_VERIFICATION.md)
- [Technical Walkthrough & Demo Guide](docs/WALKTHROUGH.md)
- [Isolated Benchmarks](BENCHMARKS.md)
- [Audit Report](AUDIT_REPORT.md)
- [Architecture](docs/ARCHITECTURE.md) | [API Reference](docs/API.md) | [Deployment Guide](docs/DEPLOYMENT.md) | [Submission Checklist](docs/SUBMISSION_CHECKLIST.md)
