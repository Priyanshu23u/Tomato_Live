# Tomato Live — Phase 2 Submission Checklist

- [x] **M1–M2 Evaluator API Contracts & Auth**: `/api/eval/actors`, `/api/orders`, `/api/orders/{id}`, `/api/orders/{id}/status`, `/api/orders/{id}/track`, `/api/riders/{id}/location`, `/api/riders/{id}/offers`, `/api/riders/{id}/offers/{offerId}/accept`, `/api/payments/webhook`, `/api/support/ask`, `/docs`.
- [x] **M3–M4 Transactional Dispatch & Outbox**: Partial unique indexes (`uq_active_order_assignment`, `uq_pending_offer_per_order`), `ck_rider_active_within_capacity`, deadlock-free lock order, transactional outbox + relay + reconciliation, DB wall-clock expiration cleanup.
- [x] **M5 Payment Webhook Security**: `X-Signature: t=...,v1=...`, constant-time HMAC-SHA256, replay window, amount check, duplicate event/payment protection, `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`.
- [x] **M6 Location & Offline Detection**: 60s heartbeat TTL, monotonic server timestamps, Redis-cached live coordinates, stale GEO cleanup.
- [x] **M7 SSE & ETA**: Subscribe-before-snapshot ordering, `X-Accel-Buffering: no`, Haversine ETA without fabricating stale `PICKED_UP` ETAs.
- [x] **G1–G2 Grounded AI Support**: Read-only tools (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`), ownership checks, mocked LLM tool-call orchestration test + deterministic fallback.
- [x] **Bonus 1–3**: Redis sliding-window rate limiting (`429` + `Retry-After`), Route-Aware Batching (`BATCHING_ENABLED`), Surge-Aware Dispatch (`SURGE_ENABLED`, `/api/dispatch/surge`).
- [x] **Verification**: 25/25 `pytest` tests passing, `ruff check` & `ruff format --check` passing, 4 benchmark scenarios + PostgreSQL invariants verified.
