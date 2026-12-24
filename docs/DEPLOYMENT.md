# Tomato Live — Deployment Guide (Docker Compose & Railway)

## 1. Railway Deployment (Same GitHub Repo, Two Services)
Deploy **API** and **Worker** from the same repository (`https://github.com/Priyanshu23u/Tomato_Live`) using the provided configs:

1. **Managed Databases**: Add **PostgreSQL 16** and **Redis 7** plugins in Railway.
2. **API Service** ([railway.api.toml](railway.api.toml)):
   - Start command: `sh -c 'alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 2'`
   - Health check path: `/health`
   - Migrations run safely in the API service before Uvicorn binds; the worker does **not** run migrations.
3. **Worker Service** ([railway.worker.toml](railway.worker.toml)):
   - Start command: `python -m app.workers.dispatch_worker`
   - Restart policy: `ALWAYS`

## 2. Required Environment Variables
| Variable | Purpose | Evaluation Default / Notes |
|---|---|---|
| `DATABASE_URL` | Async SQLAlchemy URL (`postgresql+asyncpg://...`) | Required |
| `DATABASE_SYNC_URL` | Sync Alembic URL (`postgresql+psycopg2://...`) | Required |
| `REDIS_URL` | Redis connection URL (`redis://...`) | Required |
| `JWT_SECRET_KEY` | HS256 JWT signing secret (32+ chars) | Generate securely; never commit |
| `PAYMENT_WEBHOOK_SECRET` | HMAC-SHA256 webhook secret | `whsec_aiopen_r2_test` for eval; rotate for prod |
| `EVAL_HOOK_ENABLED` | Enables `POST /api/eval/actors` | `true` for eval; `false` in prod |
| `DISPATCH_OFFER_TTL_SECONDS` | Offer expiration window | `30` |
| `RIDER_HEARTBEAT_TTL_SECONDS` | Rider offline threshold | `60` |
| `CORS_ALLOW_ORIGINS` | Comma-separated allowed origins | `*` (restrict in prod) |
| `LLM_API_URL`, `LLM_API_KEY`, `LLM_MODEL` | Optional OpenAI-compatible AI support | Deterministic fallback if unset |
| `RATE_LIMIT_ENABLED`, `RATE_LIMIT_FAIL_OPEN` | Redis sliding-window rate limiter | `true`, `true` |
| `BATCHING_ENABLED`, `SURGE_ENABLED` | Optional dispatch bonus features | `false`, `false` |

## 3. Reverse Proxy & SSE Compatibility
- `GET /api/orders/{id}/track` sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`.
- Ensure reverse proxies (Nginx/Cloudflare/Railway) allow long-lived HTTP responses (>60s) without response buffering.

## 4. Public Repository Security
- `.env` is gitignored; `.env.example` contains safe placeholders (`whsec_aiopen_r2_test` is the public evaluation test secret).
- No live LLM keys, cloud credentials, or production secrets are committed in Git history.
