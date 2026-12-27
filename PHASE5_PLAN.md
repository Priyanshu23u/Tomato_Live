# Tomato Live — Phase 5 Implementation Plan

## Section A: Vercel Deployment Compatibility (Hobby Free Tier)
1. **Vercel Entrypoint & Static CDN**:
   - Create `api/index.py` exporting `app` from `app.main`.
   - Configure `vercel.json` for FastAPI Python runtime (`maxDuration: 60` for Hobby Fluid Compute) and static frontend delivery from `public/`.
   - Create `.vercelignore` excluding `.git`, `.venv`, `tests/`, `benchmarks/`, `docker-compose.yml`, and caches.
2. **Vercel Daemon Worker**:
   - Create `Dockerfile.worker` running `python -m app.workers.dispatch_worker`.
   - Add configurable worker polling intervals (`WORKER_OUTBOX_INTERVAL_SECONDS`, `WORKER_MAINTENANCE_INTERVAL_SECONDS`, `WORKER_HEARTBEAT_INTERVAL_SECONDS`) to minimize idle Upstash Redis command usage on Hobby/Free tiers while keeping Docker Compose fast.
3. **Neon PostgreSQL & Upstash Redis**:
   - Update `app/config.py` and `app/database.py` to strip `sslmode`/`channel_binding` from `asyncpg` URLs and pass `connect_args={"ssl": "require"}` for Neon TLS, plus serverless-safe bounded pooling on Vercel.
   - Verify Upstash `rediss://` TLS compatibility with `redis.asyncio`.
4. **Serverless-Compatible SSE**:
   - Bound SSE stream duration to `45s` when running on Vercel (`SSE_MAX_DURATION_SECONDS`) and emit `event: reconnect` so the frontend Fetch+ReadableStream client reconnects seamlessly with an authoritative snapshot.

## Section B: Groq AI Integration
1. Update `app/config.py` and `.env.example` with `LLM_PROVIDER=groq`, `LLM_API_URL=https://api.groq.com/openai/v1/chat/completions`, `LLM_MODEL=openai/gpt-oss-20b`, `LLM_TIMEOUT_SECONDS=15.0`, `LLM_MAX_TOKENS=512`, `LLM_MAX_TOOL_ROUNDS=3`.
2. Upgrade `app/services/support_service.py` for bounded multi-round tool calling (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`), rate-limit/timeout fallback, and authoritative fact verification.
3. Update `scripts/smoke_ai_provider.py` to test Groq tool calling and fallback scenarios.

## Section C: Frontend Implementation (HTML5, CSS3, Vanilla JS)
Build a complete, responsive, tomato-red (`#E53935`) multi-page static frontend in `public/`:
- Pages: `index.html`, `login.html`, `register.html`, `customer.html`, `restaurant.html`, `rider.html`, `admin.html`, `tracking.html`, `support.html`, `demo.html`.
- Shared ES Modules (`public/assets/js/`): `config.js`, `api.js` (Fetch + AbortController + Fetch/ReadableStream SSE parser), `auth.js`, plus page modules.
- Shared Styles (`public/assets/css/`): `style.css`, `dashboard.css`, `responsive.css` with dark-mode toggle, KPI cards, Leaflet maps (OpenStreetMap), and Chart.js visualizations.

## Section D: Backend & Frontend Integration
Add minimal, role-scoped read/demo endpoints without breaking any evaluator contracts:
- `GET /api/orders` (customer's own orders, paginated)
- `GET /api/restaurants` (open restaurants list for customer order creation)
- `GET /api/restaurant/orders` (restaurant owner's incoming/active orders)
- `GET /api/rider/orders` (rider's assigned active orders + route sequence)
- `GET /api/admin/overview` (admin-only fleet/orders/metrics summary)
- `POST /api/demo/orders/{id}/pay` (authorized demo-only mock payment gated by `EVAL_HOOK_ENABLED=true`, never exposing `PAYMENT_WEBHOOK_SECRET` to the browser).

## Section E: Verification & Documentation
- Run full `pytest -v`, `ruff check .`, `ruff format --check .`, `scripts/smoke_e2e.py`, `scripts/smoke_ai_provider.py`.
- Verify frontend pages & responsive viewports (`375px`, `768px`, `1440px`) against the live local stack.
- Update `README.md`, `TASKS.md`, `SUBMISSION.md`, `DEPLOYMENT_STATUS.md`, `docs/DEPLOYMENT.md`, `docs/SUBMISSION_CHECKLIST.md`, `docs/ARCHITECTURE.md`, and `BENCHMARKS.md`.
