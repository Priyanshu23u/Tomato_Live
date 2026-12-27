# Tomato Live — Phase 3 Final Submission Checklist

- [x] **M1**: Auth, roles, JWT, validation & consistent errors (`POST /api/eval/actors`, `/api/v1/auth/*`).
- [x] **M2**: Order state machine & idempotent creation (`POST /api/orders`, `Idempotency-Key`, `id`/`status`/`total`).
- [x] **M3**: Efficient rider location ingestion & 60s offline detection (`POST /api/riders/{id}/location`, Redis GEO + 60s TTL).
- [x] **M4**: Async nearest-rider dispatch, 30s offers, concurrency-safe assignment, capacity accounting (`clock_timestamp()`, `populate_existing=True`, transactional outbox, `XAUTOCLAIM`).
- [x] **M5**: Live SSE tracking (`GET /api/orders/{id}/track`) & dynamic Haversine ETA.
- [x] **M6**: Signed payment webhook (`POST /api/payments/webhook`, `t=...,v1=...`, `whsec_aiopen_r2_test`, replay & amount protection).
- [x] **M7**: Grounded AI support (`POST /api/support/ask`) with read-only tools & delay classification.
- [x] **G1**: Deterministic concurrency, lock-wait expiration, and crash recovery tests (`28/28` passing).
- [x] **G2**: Isolated 120s simulator (`100` riders, `300` orders, capacity `2`, `0` violations).
- [x] **Bonus 1–3**: Redis rate limiting, route-aware batching, surge-aware assignment.
- [x] **Smoke Tests & Lint**: `smoke_e2e.py` passed (including `READY` non-regression check), `smoke_ai_provider.py` passed (`deterministic_fallback`), `ruff check` & `ruff format --check` passed.
- [x] **Deployment Ready**: `Dockerfile` (`${PORT:-8000}`), URL auto-normalization, `DEPLOYMENT_STATUS.md`, `SUBMISSION.md`, and `docs/DEPLOYMENT.md` prepared.
- [ ] **External Cloud & Live LLM**: Pending user Railway login/project creation and `LLM_API_KEY` secret entry.
