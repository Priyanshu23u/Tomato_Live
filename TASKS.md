# Tomato Live — Implementation Tasks

## Phase 1 & 2 (Complete)
- [x] Core FastAPI, PostgreSQL 16, Redis 7, SQLAlchemy 2.0, Alembic `0001_initial_schema` & `0002_phase2_hardening`
- [x] Evaluator `/api/*` contracts, transactional outbox, offer-based dispatch, timestamped webhooks, 60s geo TTL, SSE, grounded AI support, and Bonus 1–3

## Phase 3: Final Verification, Deployment Readiness & Submission (Complete)
- [x] Replace `now()` with `clock_timestamp()` after acquiring locks in `dispatch_service.py`
- [x] Restore production `DISPATCH_OFFER_TTL_SECONDS=30` and add `CORS_ALLOW_ORIGINS`
- [x] Add `.execution_options(populate_existing=True)` to all `FOR UPDATE` queries to prevent stale identity-map updates
- [x] Add route-aware ETA calculation in `get_order_tracking` when `BATCHING_ENABLED=true`
- [x] Enrich `GET /api/v1/dispatch/metrics` with pending/expired offers, ready orders, online riders, available slots, outbox backlog, and dispatch latency
- [x] Add deterministic lock-wait wall-clock expiration test, exact capacity accounting check, surge radius expansion test, and Redis outage outbox recovery test (`test_phase3_guarantees.py`)
- [x] Add public HTTP E2E smoke test (`scripts/smoke_e2e.py`) and AI provider smoke test (`scripts/smoke_ai_provider.py`)
- [x] Run isolated benchmarks A, B, C (`SIGKILL` worker crash), and D in dedicated `tomato_bench` Compose project
- [x] Audit repository & Git history for secrets; add `railway.api.toml` and `railway.worker.toml`
- [x] Update all documentation with corrected M1–M7 / G1–G2 mapping, `FINAL_VERIFICATION.md`, and `docs/WALKTHROUGH.md`

## Phase 4: Cloud Deployment Preparation & Final Submission (Complete)
- [x] Verify GitHub `main` synchronization (`origin/main` at `58ebe48`) and secret audit
- [x] Verify public order lifecycle (`offer.status = ACCEPTED` without regressing `READY` order)
- [x] Add `postgres://`/`postgresql://` URL normalization and `EVAL_HOOK_ENABLED=false` safe default in `app/config.py`
- [x] Update `Dockerfile` to respect `${PORT:-8000}` and document Railway Dashboard / `preDeployCommand` migration strategy
- [x] Add authoritative fact guard to `support_service.py` and lifecycle regression assertions to `scripts/smoke_e2e.py`
- [x] Create `DEPLOYMENT_STATUS.md` and `SUBMISSION.md`

## Phase 5: Free Vercel Deployment, Groq AI & Vanilla JS Frontend
- [x] Verify Vercel FastAPI/Daemons, Neon, Upstash, and Groq documentation and write `PHASE5_PLAN.md`
- [x] Adapt `app/config.py`, `app/database.py`, `app/workers/dispatch_worker.py`, and SSE tracking (`SSE_MAX_DURATION_SECONDS=45` + `event: reconnect`) for Vercel + Neon + Upstash
- [x] Add `api/index.py`, `vercel.json`, `.vercelignore`, and `Dockerfile.worker`
- [x] Integrate Groq AI (`openai/gpt-oss-20b`, multi-round tool calling) & update `scripts/smoke_ai_provider.py`
- [x] Add role-scoped frontend-supporting API endpoints (`GET /api/orders`, `/api/restaurants`, `/api/restaurant/orders`, `/api/rider/orders`, `/api/admin/overview`, `/api/demo/orders/{id}/pay`)
- [x] Build complete Vanilla JS/HTML/CSS frontend in `public/` (10 pages + Leaflet + Chart.js + Fetch SSE)
- [x] Run backend tests (`31/31` passed), Ruff checks (`78` files), `smoke_e2e.py`, and `smoke_ai_provider.py` (`deterministic_fallback`)
- [x] Update documentation (`README.md`, `DEPLOYMENT_STATUS.md`, `docs/DEPLOYMENT.md`, `SUBMISSION.md`, `docs/SUBMISSION_CHECKLIST.md`, `docs/ARCHITECTURE.md`, `TASKS.md`)
- [ ] User action: Configure Neon, Upstash, Groq `LLM_API_KEY`, and deploy on Vercel Hobby (`git push origin main` when ready)
- [ ] Live Chrome browser verification (pending Chrome remote debugging / live Vercel URL)
