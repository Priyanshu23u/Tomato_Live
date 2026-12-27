# Tomato Live

Real-time food delivery dispatch, live SSE tracking, grounded Groq AI support, and responsive Vanilla JavaScript operations platform built with **FastAPI**, **PostgreSQL**, **Redis**, **SQLAlchemy 2.0**, and **Alembic**.

---

## Project Overview

Tomato Live solves the core distributed-systems challenges of real-time food delivery:
- **Concurrency-safe asynchronous dispatch**: Multiple workers race to match `READY` orders with nearby online riders using PostgreSQL row-level locking, partial unique indexes, 30-second expiring offers, and transactional capacity reservations.
- **High-frequency rider telemetry**: Redis GEO + 60-second heartbeat TTLs ingest GPS pings efficiently without hammering PostgreSQL.
- **Live customer tracking**: Authenticated Server-Sent Events (SSE) stream real-time status transitions, rider coordinates, and dynamic Haversine / route-aware ETAs.
- **Grounded AI support**: Groq (`openai/gpt-oss-20b`) executes read-only, ownership-verified backend tools (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`) with deterministic fallback.

---

## Key Features

- **Mandatory Contracts (M1–M7)**: JWT auth & RBAC, idempotent order creation (`Idempotency-Key`), legal order state machine, 60s rider offline detection, 30s offer-based async dispatch, SSE live tracking & ETA, timestamped HMAC-SHA256 payment webhooks, and grounded AI support.
- **Bonus Features (1–3)**: Redis sliding-window rate limiting (`HTTP 429` + `Retry-After`), route-aware multi-order batching (`BATCHING_ENABLED`), and surge-aware search radius expansion (`SURGE_ENABLED`).
- **Frontend (`public/`)**: 10 standalone HTML5, CSS3, and Vanilla JS pages with Bootstrap 5, Leaflet + OpenStreetMap, Chart.js, dark mode, and Fetch + `ReadableStream` SSE reconnection.

---

## Technology Stack

- **Backend**: Python, FastAPI, Uvicorn, SQLAlchemy 2.0 (async), Alembic, Pydantic v2
- **Databases & Messaging**: PostgreSQL 14/16 (`asyncpg`, `psycopg2-binary`), Redis 7 (GEO, Streams, Pub/Sub, Lua)
- **AI Support**: Groq OpenAI-compatible API (`openai/gpt-oss-20b`) + deterministic fallback
- **Frontend**: HTML5, CSS3, Vanilla JavaScript (ES Modules), Bootstrap 5, Bootstrap Icons, Leaflet, Chart.js
- **Testing & Tooling**: Pytest, pytest-asyncio, Playwright (headless Chromium), Ruff, Docker Compose

---

## Prerequisites

- **Python** (3.12+ recommended; local `.venv` verified on Python 3.14)
- **PostgreSQL** (local PostgreSQL 14+ running on `localhost:5432`, or Docker PostgreSQL)
- **Docker & Docker Compose** (for Redis and/or full containerized stack)
- **Groq API Key** (already configured in `.env` as `GROQ_API_KEY` or `LLM_API_KEY` for live AI support)

---

## Environment Setup

Copy `.env.example` to `.env` if you are setting up a fresh machine (never commit `.env` to Git):

```bash
cp .env.example .env
```

Key variables in [`.env.example`](.env.example):
- `DATABASE_URL` / `DATABASE_SYNC_URL`: Async (`postgresql+asyncpg://...`) and sync (`postgresql+psycopg2://...`) PostgreSQL connection strings.
- `DB_SSL_REQUIRED`: `false` for local PostgreSQL, `true` for Neon/SSL cloud databases.
- `REDIS_URL`: `redis://localhost:6380/0` (when using Docker Compose `redis` port mapping) or `redis://localhost:6379/0`.
- `JWT_SECRET_KEY`: Random 32+ character secret for signing JWTs.
- `PAYMENT_WEBHOOK_SECRET`: `whsec_aiopen_r2_test` for competition evaluation (rotate for real production).
- `EVAL_HOOK_ENABLED` / `DEMO_MODE_ENABLED`: `false` by default in production; `true` for local evaluation and interactive `demo.html`.
- `LLM_PROVIDER` / `LLM_API_URL` / `LLM_MODEL` / `LLM_API_KEY` (or `GROQ_API_KEY`): Groq OpenAI-compatible configuration (`openai/gpt-oss-20b`).

---

## Local PostgreSQL Setup

1. Ensure your local PostgreSQL Windows service (`postgresql-x64-14` or newer) is running on `localhost:5432`.
2. Configure `DATABASE_URL` and `DATABASE_SYNC_URL` in `.env` with your local credentials:
   ```env
   DATABASE_URL=postgresql+asyncpg://postgres:LOCAL_PASSWORD@localhost:5432/tomato_live
   DATABASE_SYNC_URL=postgresql+psycopg2://postgres:LOCAL_PASSWORD@localhost:5432/tomato_live
   DB_SSL_REQUIRED=false
   ```
3. Run the idempotent database initialization script:
   ```bash
   python scripts/init_db.py
   ```
   `scripts/init_db.py` safely parses `.env`, connects to the `postgres` maintenance database, creates `tomato_live` if missing (without touching existing data or unrelated databases), runs `alembic upgrade head`, and verifies all 8 tables, partial unique indexes (`uq_active_order_assignment`, `uq_pending_offer_per_order`), and check constraints (`ck_rider_active_within_capacity`).
4. Inspect tables, indexes, and live rows anytime in **pgAdmin** by connecting to `localhost:5432` -> database `tomato_live`.

---

## Running the Application Locally

**Terminal 1 — Start Redis via Docker:**
```bash
docker compose up -d redis
```
*(Note: `docker-compose.yml` exposes Redis on host port `6380` by default to avoid colliding with other services on `6379`; set `REDIS_URL=redis://localhost:6380/0` if `6379` is already in use.)*

**Terminal 2 — Initialize DB & Start FastAPI:**
```bash
python scripts/init_db.py
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

**Terminal 3 — Start the Asynchronous Dispatch Worker:**
```bash
python -m app.workers.dispatch_worker
```

- **Frontend**: `http://127.0.0.1:8000/`
- **Interactive Demo**: `http://127.0.0.1:8000/demo.html`
- **Swagger UI**: `http://127.0.0.1:8000/docs`

---

## Docker Compose Alternative

For full containerized isolation (separate PostgreSQL 16 container on port `5433` and Redis 7 on `6380`, independent of your local PostgreSQL instance):

```bash
docker compose up -d --build
docker compose exec -T api pytest -v
```

---

## Test Logins & Synthetic Actor Setup

Public self-registration (`POST /api/v1/auth/register`) intentionally blocks `admin` accounts (`HTTP 403`).

1. **Provision Disposable Customer, Restaurant & Rider Accounts** (requires `EVAL_HOOK_ENABLED=true`):
   ```bash
   curl -X POST http://127.0.0.1:8000/api/eval/actors \
     -H "Content-Type: application/json" \
     -d '{"riders":1,"restaurants":1,"customers":1,"near":{"lat":12.9352,"lng":77.6245},"rider_capacity":2}'
   ```
   Or register individual Customer / Restaurant / Rider accounts directly via `/register.html` and sign in at `/login.html`.
2. **Bootstrap an Administrator Securely**:
   ```bash
   python scripts/bootstrap_admin.py
   ```
   Prompts interactively for `Admin email` and `Admin password` (or reads `ADMIN_EMAIL` / `ADMIN_PASSWORD` env vars) without storing or printing credentials.

---

## Frontend Pages (`public/`)

| Page | Purpose |
|---|---|
| `index.html` | Landing page with live `/health` API & Worker status badge and role entry points |
| `login.html` | JWT login form with role-based redirect |
| `register.html` | Customer / Restaurant / Rider registration (admin registration blocked) |
| `customer.html` | Restaurant browser, order placement (`Idempotency-Key`), demo pay, and order history |
| `restaurant.html` | Incoming order queue with `ACCEPTED` / `READY` / `CANCELLED` transitions |
| `rider.html` | Online/offline toggle, GPS ping simulator, 30s offer countdown & accept, pickup/deliver actions |
| `admin.html` | Live fleet & order monitor, surge metrics, and Chart.js analytics |
| `tracking.html` | Leaflet live map + Fetch `ReadableStream` SSE status, rider marker, and ETA updates |
| `support.html` | Grounded Groq AI support chat with authoritative order facts and tool-call display |
| `demo.html` | Guided 5-step end-to-end lifecycle demo executing real backend APIs |

---

## API Reference

See [`docs/API.md`](docs/API.md) for full request/response schemas. Mandatory evaluator routes:
- `POST /api/eval/actors` — Bulk synthetic actor provisioning (`riders`, `restaurants`, `customers`)
- `POST /api/orders` — Idempotent order creation (`Idempotency-Key` required; creates `status: "PLACED"`, `payment_status: "PENDING"`; returns `id`, `status`, `total`)
- `POST /api/orders/{id}/status` — Legal order state transitions (`PLACED -> ACCEPTED -> READY -> PICKED_UP -> DELIVERED`)
- `POST /api/riders/{id}/location` — High-frequency GPS ingestion & 60s online heartbeat
- `GET /api/riders/{id}/offers` — Pending rider offers (`{"offers": [{"offer_id": "...", "order_id": "..."}]}`)
- `POST /api/riders/{id}/offers/{offerId}/accept` — Lock-safe offer acceptance with `clock_timestamp()` expiration (keeps order `READY`)
- `GET /api/orders/{id}` — Order details
- `GET /api/orders/{id}/track` — Authenticated SSE live tracking (`text/event-stream`) & dynamic ETA
- `POST /api/payments/webhook` — Timestamped HMAC-SHA256 (`X-Signature: t=...,v1=...`) raw-body verification (sets `payment_status: "SUCCEEDED"` while keeping `status: "PLACED"`; rejects replays with `HTTP 409 PAYMENT_EVENT_REPLAYED`)
- `POST /api/support/ask` — Grounded Groq AI support with read-only tools
- `GET /docs` & `GET /health` — OpenAPI docs & API/PG/Redis/Worker health

---

## Feature Status

| Requirement | Description | Status |
|---|---|---|
| **M1** | Auth, roles, JWT, validation & consistent errors | Verified |
| **M2** | Order state machine & idempotent creation | Verified |
| **M3** | Rider location storage & 60s offline detection | Verified |
| **M4** | Async dispatch, nearest riders, 30s offers & capacity safety | Verified |
| **M5** | Live SSE tracking & dynamic Haversine ETA | Verified |
| **M6** | Signed payment webhook & payment-gated acceptance | Verified |
| **M7** | Grounded Groq AI support (`openai/gpt-oss-20b`) & delay classification | Verified (live Groq tool calling) |
| **G1** | Dispatch race & concurrency integration tests | Verified |
| **G2** | 100-rider / 300-order simulator | Verified (local Docker benchmarks) |
| **Bonus 1** | Redis sliding-window rate limiting | Verified |
| **Bonus 2** | Route-aware batching (`BATCHING_ENABLED`) | Verified |
| **Bonus 3** | Surge-aware assignment (`SURGE_ENABLED`) | Verified |
| **Frontend** | 10 HTML/CSS/Vanilla JS pages + Playwright verification | Verified |
| **Cloud** | Public Vercel + Neon + Upstash deployment | Pending (intentionally postponed) |

---

## Testing & Benchmarks

Reproducible verification commands:
```bash
pytest -v
ruff check .
ruff format --check .
python scripts/smoke_e2e.py --base-url http://127.0.0.1:8000
python scripts/smoke_ai_provider.py --base-url http://127.0.0.1:8000
python scripts/verify_browser.py --base-url http://127.0.0.1:8000
```

- **Automated Test Suite**: `32 / 32` tests passing (unit, integration, concurrency, lock-wait expiration, outbox recovery, Neon URL normalization, demo payment isolation, and exact evaluator contract checks).
- **Live Groq AI Smoke Test**: `AI_SMOKE_PASSED mode=groq_tool_calling` (`openai/gpt-oss-20b`).
- **Playwright Browser Verification**: `PLAYWRIGHT_VERIFICATION_PASSED pages=10 viewports=3` (desktop `1440x900`, tablet `768x1024`, mobile `375x812`, plus registration and 5-step demo workflow).
- **Fresh Isolated Benchmark (120s, `docker compose -p tomato_bench_contract`)**: `300/300` orders delivered in `123.66s` (`24,322` requests, `0` errors, `ready_to_first_offer p95 623.18 ms`, `ready_to_assigned p95 639.82 ms`, `0` double assignments, `0` capacity violations). See [`BENCHMARKS.md`](BENCHMARKS.md) and [`benchmarks/`](benchmarks/).

---

## AI Usage Log

- **Development Assistance (ChatGPT & Google Antigravity)**: Used for architecture planning, technology selection, backend/frontend implementation, concurrency auditing, security review, Playwright/pytest debugging, and documentation consolidation. All generated code and documentation were verified by automated tests (`pytest`), linter/formatter (`ruff`), HTTP smoke scripts, and headless Chromium browser tests.
- **Runtime AI Provider (Groq)**: Used at runtime via `POST /api/support/ask` (`openai/gpt-oss-20b`) strictly for read-only tool-calling orchestration over verified backend data, with deterministic fallback when keys are absent or rate limits occur.

---

## Future Deployment

Vercel free-tier deployment files ([`vercel.json`](vercel.json), [`.vercelignore`](.vercelignore), [`api/index.py`](api/index.py), [`Dockerfile.worker`](Dockerfile.worker)), Neon SSL URL normalization, and 45-second bounded SSE reconnection are retained in the repository for future cloud hosting. Public deployment is intentionally postponed and not yet live.

---

## Known Limitations

- **Approximate ETA**: Uses Haversine distance and average speed rather than live traffic routing APIs.
- **Groq Free-Tier Limits**: High request bursts can hit Groq rate limits, triggering deterministic fallback.
- **Public Deployment Pending**: Live public URL and incognito cloud verification remain pending until cloud hosting is executed.
