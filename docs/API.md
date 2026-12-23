# Tomato Live — API Documentation

Base URL: `http://localhost:8000` (versioned routes under `/api/v1`)

## Health & Observability
- `GET /health` — Returns service, PostgreSQL, Redis, and worker heartbeat status.
- `GET /metrics` — Returns in-memory counters and latency percentiles (`p50`, `p95`, `p99`).
- `GET /api/v1/dispatch/metrics` (Auth required) — Returns Redis stream length, pending messages, DLQ length, active assignments, and order counts.

## Authentication (`/api/v1/auth`)
- `POST /api/v1/auth/register` — Register a user (`customer`, `rider`, `restaurant`, `admin`).
- `POST /api/v1/auth/login` — Authenticate and receive a JWT bearer token.
- `GET /api/v1/auth/me` — Return the authenticated user profile.

## Evaluation Actor Provisioning (`/api/v1/actors`)
- `POST /api/v1/actors/customers` — Idempotently create/fetch a customer actor and JWT.
- `POST /api/v1/actors/restaurants` — Idempotently create/fetch a restaurant owner + restaurant and JWT.
- `POST /api/v1/actors/riders` — Idempotently create/fetch a rider profile (with `capacity`) and JWT.

## Orders & Webhooks (`/api/v1/orders`, `/api/v1/webhooks`)
- `POST /api/v1/orders` (`customer` or `admin`, supports `Idempotency-Key` header) — Create a new order.
- `GET /api/v1/orders/{order_id}` — Fetch order details.
- `GET /api/v1/orders/{order_id}/tracking` — Fetch live rider coordinates and dynamic ETA.
- `GET /api/v1/orders/{order_id}/events` — Server-Sent Events (SSE) stream for live order status and rider location updates.
- `POST /api/v1/orders/{order_id}/pickup` (`rider` or `admin`) — Transition `ASSIGNED -> PICKED_UP`.
- `POST /api/v1/orders/{order_id}/deliver` (`rider` or `admin`) — Transition `PICKED_UP -> DELIVERED` and atomically release rider capacity.
- `POST /api/v1/orders/{order_id}/cancel` — Transition eligible order to `CANCELLED` and release rider capacity if assigned.
- `POST /api/v1/webhooks/payment` (`X-Signature: sha256=<hmac>`) — Verify HMAC-SHA256 signature, idempotently process `payment_succeeded` / `payment_failed`, and enqueue confirmed orders for dispatch.

## Riders & Geo (`/api/v1/riders`)
- `POST /api/v1/riders/location` (`rider`) — Update rider GPS coordinates, Redis GEO index, and heartbeat TTL.
- `GET /api/v1/riders/me` (`rider`) — Get current rider profile and `active_orders_count`.
- `GET /api/v1/riders/nearby?lat=...&lng=...&radius_km=5` — Query online, heartbeat-active riders with available capacity via Redis `GEOSEARCH`.

## Dispatch (`/api/v1/dispatch`)
- `POST /api/v1/dispatch/offers/{offer_id}/accept` (`rider`) — Accept a pending dispatch offer transactionally.

## Grounded AI Support (`/api/v1/support`)
- `POST /api/v1/support/chat` — Ask support questions about an `order_id`. Calls live backend tools (`get_order_status`, `get_order_eta`, `check_cancel_eligibility`, `request_order_cancel`) with deterministic fallback when no external LLM key is configured.
