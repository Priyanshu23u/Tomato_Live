# Tomato Live — Phase 5 Final Submission Checklist

- [x] **M1**: Auth, roles, JWT, validation, admin self-registration guard (`403`), and consistent errors (`POST /api/eval/actors`, `/api/v1/auth/*`).
- [x] **M2**: Order state machine & idempotent creation (`POST /api/orders`, `Idempotency-Key`, `id`/`status`/`total`).
- [x] **M3**: Efficient rider location ingestion & 60s offline detection (`POST /api/riders/{id}/location`, Redis GEO + 60s TTL).
- [x] **M4**: Async nearest-rider dispatch, 30s offers, concurrency-safe assignment, capacity accounting (`clock_timestamp()`, `populate_existing=True`, transactional outbox, `XAUTOCLAIM`).
- [x] **M5**: Live SSE tracking (`GET /api/orders/{id}/track`, bounded `SSE_MAX_DURATION_SECONDS=45` + auto-reconnect) & dynamic Haversine ETA.
- [x] **M6**: Signed payment webhook (`POST /api/payments/webhook`, `t=...,v1=...`, `whsec_aiopen_r2_test`, replay & amount protection).
- [x] **M7**: Grounded Groq AI support (`POST /api/support/ask`, `openai/gpt-oss-20b`) with read-only tools, delay classification, and deterministic fallback.
- [x] **G1**: Deterministic concurrency, lock-wait expiration, crash recovery, Neon URL normalization, and frontend integration tests (`31/31` passing).
- [x] **G2**: Isolated 120s simulator (`100` riders, `300` orders, capacity `2`, `0` violations).
- [x] **Bonus 1–3**: Redis rate limiting, route-aware batching, surge-aware assignment.
- [x] **Frontend (`public/`)**: 10 standalone HTML5/CSS3/Vanilla JS pages (Landing, Login, Register, Customer, Restaurant, Rider, Admin, Live Tracking, AI Support, 5-Step Demo) + Leaflet + Chart.js + Fetch SSE.
- [x] **Vercel / Neon / Upstash Ready**: `vercel.json`, `api/index.py`, `.vercelignore`, `Dockerfile.worker`, Neon SSL normalization, and `DEPLOYMENT_STATUS.md`.
- [x] **Smoke Tests & Lint**: `smoke_e2e.py` passed (`E2E_SMOKE_PASSED`), `smoke_ai_provider.py` passed (`deterministic_fallback`), `ruff check` & `ruff format --check` passed (`78` files).
- [ ] **External Cloud & Live Groq LLM**: Pending user Vercel/Neon/Upstash deployment and `LLM_API_KEY` (`https://console.groq.com/keys`).
- [ ] **Live Chrome DevTools Browser Pass**: Blocked locally because Chrome remote debugging (`DevToolsActivePort`) was not active on host.
