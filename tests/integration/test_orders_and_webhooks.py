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
    assert o1.json()["status"] == "PLACED"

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

    # Valid webhook confirms payment and keeps order PLACED
    sig = compute_webhook_signature(wh_bytes)
    good_wh = await client.post(
        "/api/v1/webhooks/payment",
        content=wh_bytes,
        headers={"Content-Type": "application/json", "X-Signature": sig},
    )
    assert good_wh.status_code == 200
    assert good_wh.json()["order_status"] == "PLACED"
    assert good_wh.json()["payment_status"] == "SUCCEEDED"


@pytest.mark.asyncio
async def test_cross_customer_idempotency_and_ownership_guards(client: AsyncClient):
    """Different customers may reuse the same Idempotency-Key; cross-actor access is 403."""
    actors = (
        await client.post(
            "/api/eval/actors",
            json={
                "riders": 1,
                "restaurants": 2,
                "customers": 2,
                "near": {"lat": 12.9716, "lng": 77.5946},
            },
        )
    ).json()
    c1, c2 = actors["customers"][0], actors["customers"][1]
    r1, r2 = actors["restaurants"][0], actors["restaurants"][1]
    rider = actors["riders"][0]

    shared_key = f"shared-{uuid.uuid4().hex[:8]}"
    o1 = await client.post(
        "/api/orders",
        headers={"Authorization": f"Bearer {c1['token']}", "Idempotency-Key": shared_key},
        json={
            "restaurant_id": r1["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Pasta", "quantity": 1, "price_cents": 200}],
        },
    )
    o2 = await client.post(
        "/api/orders",
        headers={"Authorization": f"Bearer {c2['token']}", "Idempotency-Key": shared_key},
        json={
            "restaurant_id": r1["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Pasta", "quantity": 1, "price_cents": 200}],
        },
    )
    assert o1.status_code == 201 and o2.status_code == 201
    assert o1.json()["id"] != o2.json()["id"]

    oid = o1.json()["id"]
    # Unpaid order cannot transition to ACCEPTED or READY; restaurant cannot mark PICKED_UP
    for bad_status in ("ACCEPTED", "READY"):
        bad = await client.post(
            f"/api/orders/{oid}/status",
            headers={"Authorization": f"Bearer {r1['token']}"},
            json={"status": bad_status},
        )
        assert bad.status_code == 409
    for forbidden_status in ("PICKED_UP", "DELIVERED"):
        bad = await client.post(
            f"/api/orders/{oid}/status",
            headers={"Authorization": f"Bearer {r1['token']}"},
            json={"status": forbidden_status},
        )
        assert bad.status_code == 403

    # Restaurant 2 cannot read or manage Restaurant 1's order
    assert (
        await client.get(
            f"/api/orders/{oid}",
            headers={"Authorization": f"Bearer {r2['token']}"},
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/orders/{oid}/status",
            headers={"Authorization": f"Bearer {r2['token']}"},
            json={"status": "CANCELLED"},
        )
    ).status_code == 403

    # Unassigned rider cannot read or transition order
    assert (
        await client.get(
            f"/api/orders/{oid}",
            headers={"Authorization": f"Bearer {rider['token']}"},
        )
    ).status_code == 403
