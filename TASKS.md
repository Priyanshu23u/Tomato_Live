# Tomato Live — Implementation Tasks

## Phase 1 Baseline (Complete)
- [x] Core FastAPI, PostgreSQL 16, Redis 7, SQLAlchemy 2.0, Alembic `0001_initial_schema`
- [x] Docker Compose, CI workflow, initial 16 tests

## Phase 2: Audit, Production Hardening & Bonus Features (Complete)
- [x] Independent audit (`AUDIT_REPORT.md`)
- [x] Evaluator `/api/*` contract endpoints (`/api/eval/actors`, `/api/orders`, `/api/payments/webhook`, `/api/riders/*`, `/api/support/ask`, `/api/orders/{id}/track`)
- [x] Alembic migration `0002_phase2_hardening` (`READY`/`ACCEPTED` states, `outbox_events`, `uq_pending_offer_per_order`, `route_sequence`, `payment_event_id`)
- [x] Transactional outbox + async relay + stranded-order reconciliation
- [x] Offer-based dispatch with atomic capacity reservation, DB wall-clock expiration, and consistent lock order
- [x] Timestamped payment webhook (`t=...,v1=...`), amount validation, duplicate payment protection
- [x] 60s rider heartbeat TTL, monotonic timestamps, stale GEO pruning
- [x] Read-only grounded AI support tools + mocked LLM tool-calling test
- [x] Bonus 1: Redis sliding-window rate limiting (`429` + `Retry-After`)
- [x] Bonus 2: Route-aware batching (`BATCHING_ENABLED`)
- [x] Bonus 3: Surge-aware dispatch (`SURGE_ENABLED`, `/api/dispatch/surge`)
- [x] Adversarial concurrency & recovery tests (25/25 passing)
- [x] 4 benchmark scenarios (`standard_120s`, `adversarial`, `recovery`, `bonus`) + `BENCHMARKS.md`
