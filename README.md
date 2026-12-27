# Tomato Live

Production-hardened real-time food delivery dispatch, live SSE tracking, grounded Groq AI support, and responsive Vanilla JS operations platform built with **FastAPI**, **PostgreSQL 16**, **Redis 7**, **SQLAlchemy 2.0 (async)**, and **Alembic** — deployable on **Docker Compose** locally or **Vercel Hobby + Vercel Daemons + Neon + Upstash + Groq** on the free tier.

## Architecture

```
Browser UI (public/: HTML5 + CSS3 + Vanilla JS + Leaflet + Chart.js + Fetch SSE)
   │ Same-Origin HTTP / Fetch-ReadableStream SSE
   ▼
FastAPI API (api/index.py -> app.main:app) ──► PostgreSQL 16 / Neon (Orders, Riders, Outbox, Partial Unique Indexes)
   │                                                  ▲
   │ Redis Pub/Sub / GEO / Rate Limits                │ Outbox Relay + FOR UPDATE SKIP LOCKED + clock_timestamp()
   ▼                                                  ▼
Redis 7 / Upstash (Streams + AOF) ◄────────── Dispatch Worker (Dockerfile.worker / Vercel Daemon, Offer TTL=30s)
```

## Key Features
- **Evaluator Contracts (`/api/*` & `/docs`)**: Bulk actor provisioning (`POST /api/eval/actors`), idempotent orders (`POST /api/orders`), state machine (`POST /api/orders/{id}/status`), rider location & offers (`POST /api/riders/{id}/location`, `GET /api/riders/{id}/offers`, `POST /api/riders/{id}/offers/{offerId}/accept`), bounded SSE tracking (`GET /api/orders/{id}/track`), signed webhooks (`POST /api/payments/webhook`), and grounded AI support (`POST /api/support/ask`).
- **Concurrency & Reliability**: Partial unique indexes (`uq_active_order_assignment`, `uq_pending_offer_per_order`), `ck_rider_active_within_capacity`, deadlock-free `Order -> DispatchOffer -> OrderAssignment -> Rider` lock order, `clock_timestamp()` wall-clock expiration, `.execution_options(populate_existing=True)`, transactional outbox + `XAUTOCLAIM` + reconciliation.
- **Grounded Groq AI Support**: OpenAI-compatible tool calling (`LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-20b`, `https://api.groq.com/openai/v1/chat/completions`) over read-only ownership-verified tools with deterministic fallback.
- **Responsive Vanilla JS Frontend (`public/`)**: 10 standalone HTML/CSS/ES-module pages (`index.html`, `login.html`, `register.html`, `customer.html`, `restaurant.html`, `rider.html`, `admin.html`, `tracking.html`, `support.html`, `demo.html`) with dark mode, Leaflet maps, Chart.js analytics, and Fetch + `ReadableStream` Bearer-authenticated SSE reconnection.
- **Bonus Features**: Redis sliding-window rate limiting (`429` + `Retry-After`), route-aware batching (`BATCHING_ENABLED`), and surge-aware assignment (`SURGE_ENABLED`, `GET /api/dispatch/surge`).

## Quick Start & Reproducible Verification

```bash
cp .env.example .env
docker compose up -d --build
docker compose exec -T api pytest -v
docker compose exec -T api ruff check .
docker compose exec -T api ruff format --check .
docker compose exec -T api python scripts/smoke_e2e.py --base-url http://localhost:8000
docker compose exec -T api python scripts/smoke_ai_provider.py --base-url http://localhost:8000
```

Open `http://localhost:8000/` for the web platform, `http://localhost:8000/demo.html` for the 5-step interactive competition demo, and `http://localhost:8000/docs` for Swagger UI.

## Isolated Benchmark Highlights (100 Riders, 300 Orders, Capacity 2, 120s)
See [BENCHMARKS.md](BENCHMARKS.md) for all 4 isolated scenarios (`standard`, `adversarial`, `SIGKILL` recovery, `bonus`).
- **Completion**: `300 / 300` (`100.0%`) delivered in `123.64s` (`119.62s` creation + `4.0s` drain)
- **Throughput & Errors**: `23,765` HTTP requests (`0` errors), `2,251` periodic 5s GPS pings (`18.21 req/s`)
- **Latency**: `ready_to_first_offer` `p50 333.36 ms / p95 616.95 ms`; `ready_to_assigned` `p50 350.00 ms / p95 652.19 ms`
- **Invariants**: `0` double assignments, `0` capacity violations, `200/200` slots freed

## Documentation
- [Competition Submission Summary](SUBMISSION.md)
- [Deployment & Live AI Status](DEPLOYMENT_STATUS.md)
- [Vercel, Neon, Upstash & Groq Deployment Guide](docs/DEPLOYMENT.md)
- [Final Verification & Traceability Matrix (M1–M7, G1–G2)](FINAL_VERIFICATION.md)
- [Technical Walkthrough & Demo Guide](docs/WALKTHROUGH.md)
- [Isolated Benchmarks](BENCHMARKS.md)
- [Audit Report](AUDIT_REPORT.md)
- [Architecture](docs/ARCHITECTURE.md) | [API Reference](docs/API.md) | [Submission Checklist](docs/SUBMISSION_CHECKLIST.md)
