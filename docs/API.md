# Tomato Live — API Documentation

Base URL: `http://localhost:8000` (Interactive Swagger UI at `GET /docs`)

## Evaluator Contract Endpoints (`/api/*`)

### Evaluation Actors
- `POST /api/eval/actors` (gated by `EVAL_HOOK_ENABLED=true`)
  - Request: `{"riders": 100, "restaurants": 5, "customers": 100, "near": {"lat": 12.9716, "lng": 77.5946}, "rider_capacity": 2}`
  - Response (`201`): `{"riders": [{"id": "...", "token": "...", "capacity": 2}], "restaurants": [{"id": "...", "token": "..."}], "customers": [{"id": "...", "token": "..."}]}`

### Orders & Lifecycle
- `POST /api/orders` (`customer` or `admin`; **requires** `Idempotency-Key` header)
  - Response (`201`): Includes `id`, `status`, `total`, `total_amount_cents`, and timestamps.
- `GET /api/orders/{id}` — Fetch order details (customer ownership enforced).
- `POST /api/orders/{id}/status` — Transition order status (`PICKED_UP`, `DELIVERED`, `CANCELLED`, etc.; unpaid orders cannot transition to `ACCEPTED`).
- `GET /api/orders/{id}/track` — SSE (`text/event-stream`) live tracking with initial `snapshot`, live `update` events, and `heartbeat`.

### Payments Webhook
- `POST /api/payments/webhook`
  - Header: `X-Signature: t=UNIX_SECONDS,v1=HEX_HMAC_SHA256` (HMAC-SHA256 over `"{t}." + raw_body` using `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`).
  - Body: `{"id": "evt_unique_id", "type": "payment.succeeded", "data": {"order_id": "...", "amount": 250}}`.
  - Rejects missing/malformed/stale/future timestamps (`401`), amount mismatches (`400`), and deduplicates both identical `event_id`s and different `event_id`s for already-paid orders.

### Riders & Dispatch Offers
- `POST /api/riders/{id}/location` (`rider` or `admin`) — Update GPS coordinates, Redis GEO, and 60s heartbeat TTL.
- `GET /api/riders/{id}/offers` (`rider` or `admin`) — Returns `{"offers": [{"offer_id": "...", "order_id": "...", "expires_at": "..."}]}`.
- `POST /api/riders/{id}/offers/{offerId}/accept` (`rider` or `admin`) — Atomically accept a pending offer (validates DB wall-clock `expires_at > now()`, commits cleanup on late accept before returning `409`).
- `GET /api/dispatch/surge` (auth required) — Returns live zone demand-to-capacity surge metrics.

### Grounded AI Support
- `POST /api/support/ask` (auth required)
  - Body: `{"question": "Where is my order?", "order_id": "..."}` (also accepts `message`).
  - Executes read-only backend tools (`get_order_details`, `get_order_timeline`, `get_rider_tracking`, `classify_delay_reason`) with strict customer ownership checks and returns `answer`, `facts`, and `tool_calls`.

## Health, Metrics & Legacy `/api/v1/*`
- `GET /health` — Service, PostgreSQL, Redis, and worker heartbeat status.
- `GET /metrics` — In-memory request/dispatch counters and latency percentiles.
- Legacy `/api/v1/*` routes remain available for backward compatibility.
