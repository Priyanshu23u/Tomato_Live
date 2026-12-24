# Tomato Live — Deployment & Operational Readiness

## 1. Environment Configuration
Copy `.env.example` to `.env` and configure secrets:
- `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test` (evaluation default; use a strong secret in production)
- `EVAL_HOOK_ENABLED=true` (set `false` in non-evaluation production)
- `JWT_SECRET_KEY` (32+ random characters)
- `RIDER_HEARTBEAT_TTL_SECONDS=60`
- `RATE_LIMIT_ENABLED=true` (`RATE_LIMIT_FAIL_OPEN=true`)
- `BATCHING_ENABLED=false` / `SURGE_ENABLED=false` (toggleable feature flags)

## 2. Docker Compose Stack
```bash
docker compose up -d --build
```
Services:
- `postgres` (`postgres:16-alpine`, persistent `pgdata` volume, `pg_isready` healthcheck)
- `redis` (`redis:7-alpine`, `--appendonly yes` AOF persistence, `redisdata` volume, `redis-cli ping` healthcheck)
- `migrate` (runs `alembic upgrade head` including `0002_phase2_hardening`)
- `api` (Uvicorn 2 workers, non-root `appuser`, `GET /health` healthcheck)
- `worker` (async dispatch + outbox relay + offer expiration + reconciliation, non-root `appuser`, Redis `worker:heartbeat` healthcheck)

## 3. Public Repository Security
- `.env` is excluded via `.gitignore`.
- No live LLM keys or production credentials are committed in Git history.
