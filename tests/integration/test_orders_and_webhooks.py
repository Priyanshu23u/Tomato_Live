import json
import uuid

import pytest
from httpx import AsyncClient

from app.core.security import compute_webhook_signature


@pytest.mark.asyncio
async def test_order_idempotency_and_signed_webhook(client: AsyncClient):
    tag = uuid.uuid4().hex[:8]
    c = await client.post(
        "/api/v1/actors/customers",
        json={"email": f"ordc_{tag}@example.com"},
    )
    cust_token = c.json()["access_token"]

    r = await client.post(
        "/api/v1/actors/restaurants",
        json={"email": f"ordr_{tag}@example.com", "lat": 12.9716, "lng": 77.5946},
    )
    rest_id = r.json()["actor_id"]

    idem_key = f"idem-{tag}"
    body = {
        "restaurant_id": rest_id,
        "delivery_lat": 12.98,
        "delivery_lng": 77.60,
        "delivery_address": "123 Main St",
        "items": [{"name": "Pasta", "quantity": 2, "price_cents": 800}],
    }
    o1 = await client.post(
        "/api/v1/orders",
        headers={"Authorization": f"Bearer {cust_token}", "Idempotency-Key": idem_key},
        json=body,
    )
    assert o1.status_code == 201
    order_id = o1.json()["id"]
    assert o1.json()["status"] == "PAYMENT_PENDING"

    # Replay same idempotency key returns exact same order
    o2 = await client.post(
        "/api/v1/orders",
        headers={"Authorization": f"Bearer {cust_token}", "Idempotency-Key": idem_key},
        json=body,
    )
    assert o2.status_code == 201
    assert o2.json()["id"] == order_id

    # Invalid webhook signature rejected
    wh_bytes = json.dumps(
        {
            "event_id": f"evt-{tag}",
            "event_type": "payment_succeeded",
            "order_id": order_id,
            "amount_cents": 1600,
        }
    ).encode("utf-8")
    bad_wh = await client.post(
        "/api/v1/webhooks/payment",
        content=wh_bytes,
        headers={"Content-Type": "application/json", "X-Signature": "sha256=invalid"},
    )
    assert bad_wh.status_code == 401

    # Valid webhook transitions order to DISPATCHING
    sig = compute_webhook_signature(wh_bytes)
    good_wh = await client.post(
        "/api/v1/webhooks/payment",
        content=wh_bytes,
        headers={"Content-Type": "application/json", "X-Signature": sig},
    )
    assert good_wh.status_code == 200
    assert good_wh.json()["order_status"] == "DISPATCHING"
