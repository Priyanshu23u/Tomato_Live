# Tomato Live — Deployment & Live Integration Status

**Last Updated**: 2026-12-27  
**GitHub Repository**: `https://github.com/Priyanshu23u/Tomato_Live`  
**Branch**: `main`

---

## 1. Current Status Summary
- **Local Docker Compose Stack**: Verified healthy (`api`, `worker`, `postgres:16-alpine`, `redis:7-alpine --appendonly yes`).
- **Cloud Deployment (Railway)**: **Prepared, Pending User Account / Authorization**
  - `railway` CLI is not installed and no `RAILWAY_TOKEN` is present in the environment.
  - No cloud project or billable infrastructure was created without explicit user authorization.
  - Railway configuration is fully prepared (dashboard instructions + `preDeployCommand` + `Dockerfile` `PORT` binding + `postgres://`/`postgresql://` URL auto-normalization).
- **Live External AI Provider (M7)**: **Mock & Fallback Verified; Live Provider Call Pending Credentials**
  - `LLM_API_KEY` / `LLM_API_URL` are not set in the local environment.
  - OpenAI-compatible tool-calling orchestration is verified via controlled mock (`test_support_ownership_prompt_injection_and_mocked_llm_tool_call`) and deterministic fallback (`scripts/smoke_ai_provider.py`).

---

## 2. Exact Environment Variable Matrix (Railway API & Worker)

| Variable | API Service | Worker Service | Value / Reference |
|---|---|---|---|
| `DATABASE_URL` | Yes | Yes | `${{Postgres.DATABASE_URL}}` (auto-normalized to `postgresql+asyncpg://`) |
| `DATABASE_SYNC_URL` | Yes (pre-deploy) | Optional | Auto-derived `postgresql+psycopg2://` from `DATABASE_URL` if unset |
| `REDIS_URL` | Yes | Yes | `${{Redis.REDIS_URL}}` |
| `JWT_SECRET_KEY` | Yes | No | Generate 32+ char random secret (e.g. `openssl rand -hex 32`) |
| `PAYMENT_WEBHOOK_SECRET` | Yes | No | `whsec_aiopen_r2_test` (evaluation) / rotate for production |
| `EVAL_HOOK_ENABLED` | Yes | No | `true` (evaluation) / `false` (non-evaluation production) |
| `DISPATCH_OFFER_TTL_SECONDS` | Yes | Yes | `30` |
| `RIDER_HEARTBEAT_TTL_SECONDS` | Yes | Yes | `60` |
| `DB_POOL_SIZE` | Yes | Yes | `10` (recommended for starter cloud Postgres) |
| `DB_MAX_OVERFLOW` | Yes | Yes | `10` |
| `RATE_LIMIT_ENABLED` | Yes | No | `true` |
| `RATE_LIMIT_FAIL_OPEN` | Yes | No | `true` |
| `BATCHING_ENABLED` | Yes | Yes | `true` (for evaluation bonus) / `false` |
| `SURGE_ENABLED` | Yes | Yes | `true` (for evaluation bonus) / `false` |
| `CORS_ALLOW_ORIGINS` | Yes | No | `*` (restrict in production) |
| `LLM_API_URL` | Yes | No | e.g. `https://api.openai.com/v1/chat/completions` |
| `LLM_API_KEY` | Yes | No | Provider API key (enter in Railway Secrets / `.env` only) |
| `LLM_MODEL` | Yes | No | `gpt-4o-mini` |
| `LLM_TIMEOUT_SECONDS` | Yes | No | `10.0` |

---

## 3. Exact User Actions Required to Go Live
1. **Push latest local commit to GitHub** (`git push origin main`).
2. **Create Railway Project** with 4 services in the same private network:
   - **PostgreSQL 16** plugin + **Redis 7** plugin (enable AOF persistence if configurable).
   - **API Service**: Connect `Priyanshu23u/Tomato_Live` (`Dockerfile` builder), set Pre-Deploy Command `alembic upgrade head`, Start Command `sh -c 'uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 2'`, Healthcheck Path `/health`, and generate a public HTTPS domain.
   - **Worker Service**: Connect `Priyanshu23u/Tomato_Live` (`Dockerfile` builder), Start Command `python -m app.workers.dispatch_worker`, Restart Policy `ALWAYS`, **no** public domain and **no** HTTP healthcheck.
3. **Set Secrets** in Railway service variables (including `JWT_SECRET_KEY`, `LLM_API_URL`, `LLM_API_KEY`, and `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`).
4. **Verify Live Deployment**:
   ```bash
   python scripts/smoke_e2e.py --base-url https://<ACTUAL_RAILWAY_DOMAIN>
   python scripts/smoke_ai_provider.py --base-url https://<ACTUAL_RAILWAY_DOMAIN>
   ```
