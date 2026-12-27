# Tomato Live — Deployment Guide (Docker Compose & Railway)

> **Note on Railway Config-as-Code**: Legacy `railway.toml` / `railway.json` Config-as-Code has a hard cutoff on **January 1, 2027**. Configure the 4 services directly in the **Railway Dashboard** (or Railway IaC) using the settings below.

## 1. Railway 4-Service Architecture (Same GitHub Repo)
Repository: `https://github.com/Priyanshu23u/Tomato_Live`

1. **PostgreSQL 16** (Railway managed plugin, private network only, persistent volume)
2. **Redis 7** (Railway managed plugin, private network only, persistent volume + AOF enabled)
3. **API Service** (`Dockerfile` builder):
   - **Pre-Deploy Command**: `alembic upgrade head` (runs once before API serves traffic; never run migrations in the worker)
   - **Start Command**: `sh -c 'uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 2'`
   - **Healthcheck Path**: `/health`
   - **Public HTTPS Domain**: Enabled (Swagger at `/docs`, SSE at `/api/orders/{id}/track`)
4. **Worker Service** (`Dockerfile` builder):
   - **Start Command**: `python -m app.workers.dispatch_worker`
   - **Restart Policy**: `ALWAYS`
   - **Public Domain / HTTP Healthcheck**: None (uses Redis `worker:heartbeat` key)

## 2. Database URL Normalization & Connection Pooling
- `app/config.py` automatically normalizes `postgres://` and `postgresql://` (injected via `${{Postgres.DATABASE_URL}}`) to `postgresql+asyncpg://` and derives `DATABASE_SYNC_URL` (`postgresql+psycopg2://`) for Alembic.
- Recommended cloud pool settings: `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=10`.

## 3. Environment Variables
See [DEPLOYMENT_STATUS.md](../DEPLOYMENT_STATUS.md) for the exact per-service environment variable matrix.
- For **evaluation deployments**: set `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`, `EVAL_HOOK_ENABLED=true`, `DISPATCH_OFFER_TTL_SECONDS=30`, `RIDER_HEARTBEAT_TTL_SECONDS=60`.
- For **non-evaluation production**: `EVAL_HOOK_ENABLED` defaults to `false` in `app/config.py`, and `PAYMENT_WEBHOOK_SECRET` & `JWT_SECRET_KEY` must be uniquely generated.

## 4. SSE & Reverse Proxy Compatibility
- `GET /api/orders/{id}/track` sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`.
- Ensure proxy read timeouts exceed 60s and response buffering is disabled.
