# Tomato Live — Deployment Guide (Vercel Free Tier, Neon, Upstash, Groq & Docker Compose)

## 1. Primary Cloud Architecture (Free Tier — Same-Origin Vercel)
Repository: `https://github.com/Priyanshu23u/Tomato_Live`

1. **Vercel Hobby (Static + FastAPI ASGI)**:
   - `public/` is served directly as static HTML5/CSS3/Vanilla JS assets.
   - `vercel.json` routes `/api/(.*)`, `/docs`, `/openapi.json`, `/health`, and `/metrics` to `api/index.py` (which exports `app` from `app.main`).
   - `SSE_MAX_DURATION_SECONDS=45` keeps `GET /api/orders/{id}/track` within Vercel Hobby's 60s function limit; `public/assets/js/api.js` (`streamSSE`) automatically reconnects and fetches a fresh snapshot.
2. **Vercel Daemon (Async Dispatch Worker)**:
   - `Dockerfile.worker` runs `python -m app.workers.dispatch_worker` for Production deployments (`5 Active CPU-hours` and `420 GB-hours` monthly Hobby allowance).
   - Preserves Redis Streams consumer group, `XAUTOCLAIM`, transactional outbox relay, 30s offer expiration, and stranded-order reconciliation.
3. **Neon PostgreSQL 16 (Free Plan)**:
   - `app/config.py` strips `sslmode` / `channel_binding` query parameters from `DATABASE_URL` for `asyncpg` and sets `DB_SSL_REQUIRED=True` automatically when `sslmode=require` or `neon.tech` is detected (`app/database.py` passes `connect_args={"ssl": "require"}` and uses `pool_size=3, max_overflow=5` when `VERCEL` is set).
   - Run migrations once via direct Neon URL: `DATABASE_SYNC_URL="postgresql+psycopg2://..." alembic upgrade head`.
4. **Upstash Redis 7 (Free Plan)**:
   - Connect via `rediss://` TLS URL (`REDIS_URL`). Supports `GEOADD`, `GEOSEARCH`, `SETEX`, `XADD`/`XREADGROUP`/`XAUTOCLAIM`/`XACK`, Lua sliding-window rate limiting, and Pub/Sub.
   - Tune `WORKER_OUTBOX_INTERVAL_SECONDS=1.0` and `WORKER_MAINTENANCE_INTERVAL_SECONDS=5.0` in free-tier cloud if you want to minimize idle Redis command usage.
5. **Groq Free-Tier AI (`https://console.groq.com/keys`)**:
   - `LLM_PROVIDER=groq`, `LLM_API_URL=https://api.groq.com/openai/v1/chat/completions`, `LLM_MODEL=openai/gpt-oss-20b`, `LLM_API_KEY=<your_groq_key>`.

## 2. Environment Variables
See [DEPLOYMENT_STATUS.md](../DEPLOYMENT_STATUS.md) for the exact per-service environment variable matrix.
- For **evaluation / interactive demo**: set `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`, `EVAL_HOOK_ENABLED=true`, `DISPATCH_OFFER_TTL_SECONDS=30`, `RIDER_HEARTBEAT_TTL_SECONDS=60`.
- For **strict production**: `EVAL_HOOK_ENABLED` defaults to `false`, and `PAYMENT_WEBHOOK_SECRET` & `JWT_SECRET_KEY` must be uniquely generated.

## 3. Local Development (Docker Compose)
```bash
cp .env.example .env
docker compose up -d --build
```
- API & Frontend: `http://localhost:8000`
- Swagger UI: `http://localhost:8000/docs`

## 4. Legacy Alternative: Railway
`railway.api.toml` and `railway.worker.toml` are retained in the repository for reference only. Note that Railway's legacy TOML/JSON Config-as-Code has a cutoff on **January 1, 2027**; Vercel Hobby + Neon + Upstash is the primary Phase 5 deployment target.
