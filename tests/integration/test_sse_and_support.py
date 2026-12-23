import uuid

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_tracking_eta_and_grounded_support(client: AsyncClient):
    tag = uuid.uuid4().hex[:8]
    c = await client.post(
        "/api/v1/actors/customers",
        json={"email": f"supc_{tag}@example.com"},
    )
    cust_token = c.json()["access_token"]

    r = await client.post(
        "/api/v1/actors/restaurants",
        json={"email": f"supr_{tag}@example.com", "lat": 12.9716, "lng": 77.5946},
    )
    rest_id = r.json()["actor_id"]

    o = await client.post(
        "/api/v1/orders",
        headers={"Authorization": f"Bearer {cust_token}"},
        json={
            "restaurant_id": rest_id,
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "delivery_address": "45 Park Ave",
            "items": [{"name": "Burger", "quantity": 1, "price_cents": 500}],
            "auto_confirm": True,
        },
    )
    assert o.status_code == 201
    order_id = o.json()["id"]

    trk = await client.get(
        f"/api/v1/orders/{order_id}/tracking",
        headers={"Authorization": f"Bearer {cust_token}"},
    )
    assert trk.status_code == 200
    assert trk.json()["eta_minutes"] >= 2

    # Grounded AI support ETA query
    sup_eta = await client.post(
        "/api/v1/support/chat",
        headers={"Authorization": f"Bearer {cust_token}"},
        json={"message": "What is my ETA?", "order_id": order_id},
    )
    assert sup_eta.status_code == 200
    body = sup_eta.json()
    assert body["grounded"] is True
    assert any(tc["tool_name"] == "get_order_eta" for tc in body["tool_calls"])

    # Grounded AI support cancel
    sup_cancel = await client.post(
        "/api/v1/support/chat",
        headers={"Authorization": f"Bearer {cust_token}"},
        json={"message": "Please cancel my order now", "order_id": order_id},
    )
    assert sup_cancel.status_code == 200
    assert "CANCELLED" in sup_cancel.json()["reply"]


@pytest.mark.asyncio
async def test_sse_stream_emits_snapshot_and_updates(client: AsyncClient):
    import asyncio

    tag = uuid.uuid4().hex[:8]
    c = await client.post(
        "/api/v1/actors/customers",
        json={"email": f"ssec_{tag}@example.com"},
    )
    cust_token = c.json()["access_token"]
    headers = {"Authorization": f"Bearer {cust_token}"}

    r = await client.post(
        "/api/v1/actors/restaurants",
        json={"email": f"sser_{tag}@example.com", "lat": 12.9716, "lng": 77.5946},
    )
    rest_id = r.json()["actor_id"]

    o = await client.post(
        "/api/v1/orders",
        headers=headers,
        json={
            "restaurant_id": rest_id,
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "delivery_address": "10 SSE Lane",
            "items": [{"name": "Salad", "quantity": 1, "price_cents": 600}],
        },
    )
    order_id = o.json()["id"]

    cancel_resp = await client.post(f"/api/v1/orders/{order_id}/cancel", headers=headers)
    assert cancel_resp.status_code == 200

    events: list[str] = []
    async with asyncio.timeout(10.0):
        stream_url = f"/api/v1/orders/{order_id}/events"
        async with client.stream("GET", stream_url, headers=headers) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers.get("content-type", "")
            async for line in resp.aiter_lines():
                if line.startswith("event:") or line.startswith("data:"):
                    events.append(line)

    joined = "\n".join(events)
    assert "snapshot" in joined
    assert "CANCELLED" in joined
