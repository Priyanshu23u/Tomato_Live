# Tomato Live — Deployment & Live Integration Status

**Last Updated**: 2026-12-27  
**GitHub Repository**: `https://github.com/Priyanshu23u/Tomato_Live`  
**Branch**: `main`

---

## 1. Current Status Summary
- **Local Docker Compose Stack**: Verified healthy (`api`, `worker`, `postgres:16-alpine`, `redis:7-alpine --appendonly yes`), `31/31` pytest tests passing, `ruff check` & `ruff format --check` passing, `smoke_e2e.py` passing (`E2E_SMOKE_PASSED`).
- **Cloud Deployment (Vercel Hobby + Vercel Daemons + Neon + Upstash)**: **Prepared, Pending User Account / Credentials**
  - `vercel` CLI is not installed locally and no Neon/Upstash/Vercel credentials are present in the environment.
  - Backend and frontend are configured for same-origin Vercel deployment (`vercel.json`, `api/index.py`, `public/`, `Dockerfile.worker`, bounded `SSE_MAX_DURATION_SECONDS=45`, Neon `sslmode`/`channel_binding` URL normalization, serverless pool sizing).
  - Note: Vercel Hobby Daemons include `5 Active CPU-hours` and `420 GB-hours` provisioned memory per month (Production deployments only), which is suitable for competition demos and bounded evaluation runs, not unbounded 24/7 high-load production.
- **Live External AI Provider (M7 — Groq)**: **Mock & Fallback Verified; Live Provider Call Pending `LLM_API_KEY`**
  - Configured for Groq OpenAI-compatible tool calling (`LLM_PROVIDER=groq`, `LLM_API_URL=https://api.groq.com/openai/v1/chat/completions`, `LLM_MODEL=openai/gpt-oss-20b`, `LLM_TIMEOUT_SECONDS=15.0`, `LLM_MAX_TOKENS=512`, `LLM_MAX_TOOL_ROUNDS=3`).
  - `LLM_API_KEY` is not set locally; `scripts/smoke_ai_provider.py` verified deterministic fallback (`AI_SMOKE_PASSED mode=deterministic_fallback`), and `test_support_ownership_prompt_injection_and_mocked_llm_tool_call` verified multi-round tool-calling orchestration via mock.

---

## 2. Exact Environment Variable Matrix (Vercel API & Worker Daemon)

| Variable | Vercel API (`api/index.py`) | Worker Daemon (`Dockerfile.worker`) | Value / Source |
|---|---|---|---|
| `DATABASE_URL` | Yes | Yes | Neon pooled URL (`postgresql://...?sslmode=require`, auto-normalized to `postgresql+asyncpg://`) |
| `DATABASE_SYNC_URL` | CI / Migration CLI | Optional | Neon direct URL (`postgresql+psycopg2://...`) for `alembic upgrade head` |
| `REDIS_URL` | Yes | Yes | Upstash Redis TLS URI (`rediss://default:<token>@<endpoint>:6379`) |
| `JWT_SECRET_KEY` | Yes | No | Generate 32+ char random secret (`openssl rand -hex 32`) |
| `PAYMENT_WEBHOOK_SECRET` | Yes | No | `whsec_aiopen_r2_test` (evaluation) / rotate for production |
| `EVAL_HOOK_ENABLED` | Yes | No | `true` (evaluation/demo) / `false` (strict production default) |
| `DISPATCH_OFFER_TTL_SECONDS` | Yes | Yes | `30` |
| `RIDER_HEARTBEAT_TTL_SECONDS` | Yes | Yes | `60` |
| `SSE_MAX_DURATION_SECONDS` | Yes | No | `45` (stays under Vercel Hobby 60s function limit; frontend auto-reconnects) |
| `WORKER_OUTBOX_INTERVAL_SECONDS` | No | Yes | `0.5` (or `1.0` to conserve Upstash Redis commands) |
| `WORKER_MAINTENANCE_INTERVAL_SECONDS` | No | Yes | `2.0` |
| `WORKER_HEARTBEAT_INTERVAL_SECONDS` | No | Yes | `10.0` |
| `RATE_LIMIT_ENABLED` | Yes | No | `true` |
| `RATE_LIMIT_FAIL_OPEN` | Yes | No | `true` |
| `BATCHING_ENABLED` | Yes | Yes | `true` |
| `SURGE_ENABLED` | Yes | Yes | `true` |
| `CORS_ALLOW_ORIGINS` | Yes | No | `*` (or exact Vercel deployment origin) |
| `LLM_PROVIDER` | Yes | No | `groq` |
| `LLM_API_URL` | Yes | No | `https://api.groq.com/openai/v1/chat/completions` |
| `LLM_API_KEY` | Yes | No | Groq API key from `https://console.groq.com/keys` |
| `LLM_MODEL` | Yes | No | `openai/gpt-oss-20b` |
| `LLM_TIMEOUT_SECONDS` | Yes | No | `15.0` |
| `LLM_MAX_TOKENS` | Yes | No | `512` |
| `LLM_MAX_TOOL_ROUNDS` | Yes | No | `3` |

---

## 3. Exact User Actions Required to Go Live
1. **Create Free Cloud Accounts & Keys** (no credit card / no paid upgrades):
   - **Neon**: Create a free PostgreSQL 16 project, copy the pooled connection string (`DATABASE_URL`) and direct connection string (`DATABASE_SYNC_URL`).
   - **Upstash**: Create a free Redis database and copy the `rediss://` TLS URL (`REDIS_URL`).
   - **Groq**: Create a free API key at `https://console.groq.com/keys` (`LLM_API_KEY`).
2. **Run Alembic Migrations Against Neon** (once from local/CI before serving traffic):
   ```bash
   DATABASE_SYNC_URL="postgresql+psycopg2://..." alembic upgrade head
   ```
3. **Push to GitHub & Deploy on Vercel Hobby**:
   - Push `main` (`git push origin main`), import `Priyanshu23u/Tomato_Live` in Vercel, configure the environment variables above, and deploy Production (Vercel serves `public/` statically, runs `api/index.py`, and starts the `Dockerfile.worker` Daemon).
4. **Verify Live Deployment & Groq Tool Calling**:
   ```bash
   python scripts/smoke_e2e.py --base-url https://<ACTUAL_VERCEL_DOMAIN>
   python scripts/smoke_ai_provider.py --base-url https://<ACTUAL_VERCEL_DOMAIN>
   ```
