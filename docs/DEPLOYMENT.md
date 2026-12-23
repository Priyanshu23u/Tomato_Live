# Tomato Live — Deployment Instructions

## 1. Prerequisites
- Docker Engine 24+ and Docker Compose v2+
- A strong `JWT_SECRET_KEY` (32+ random characters) and `PAYMENT_WEBHOOK_SECRET`
- Managed or containerized PostgreSQL 16 and Redis 7

## 2. Environment Configuration
Copy `.env.example` to `.env` and set production secrets:
```bash
cp .env.example .env
```
Key variables to review before production deployment:
- `APP_ENV=production`
- `JWT_SECRET_KEY` — Must be changed from the default example value
- `PAYMENT_WEBHOOK_SECRET` — Must match your payment provider's HMAC-SHA256 secret
- `DATABASE_URL` / `DATABASE_SYNC_URL` — PostgreSQL connection strings
- `REDIS_URL` — Redis connection string
- `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` — Tune according to Postgres `max_connections`
- `DISPATCH_WORKER_CONCURRENCY` — Number of concurrent dispatch tasks per worker replica

## 3. Running with Docker Compose (Local / Staging / Single-Node Production)
```bash
docker compose up -d --build
```
This starts:
1. `postgres` (PostgreSQL 16 with healthcheck)
2. `redis` (Redis 7 with healthcheck)
3. `migrate` (runs `alembic upgrade head` once DB is healthy)
4. `api` (Uvicorn with 2 workers on port `8000`, healthchecked at `GET /health`)
5. `worker` (Asynchronous Redis Streams dispatch worker, healthchecked via `worker:heartbeat`)

## 4. Verifying Deployment
1. Check container health:
   ```bash
   docker compose ps
   ```
2. Verify API & dependency health:
   ```bash
   curl -fsS http://localhost:8000/health
   ```
   Expected: `{"status":"ok","service":"Tomato Live","postgres":"ok","redis":"ok","worker_active":true}`
3. Run database migration status check:
   ```bash
   docker compose run --rm migrate alembic current
   ```

## 5. Scaling Workers & Zero-Downtime Restarts
- Scale dispatch workers horizontally:
  ```bash
  docker compose up -d --scale worker=2
  ```
- Each worker uses a unique consumer name (`worker-<pid>`) in the `dispatch_workers` Redis consumer group and runs `XAUTOCLAIM` on startup and every 3 seconds to recover unacknowledged messages from crashed replicas.
