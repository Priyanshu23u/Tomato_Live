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
