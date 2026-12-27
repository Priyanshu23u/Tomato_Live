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
        json={"message": "Where is my order?", "order_id": order_id},
    )
    assert sup_eta.status_code == 200
    body = sup_eta.json()
    assert body["grounded"] is True
    assert any(tc["tool_name"] == "get_rider_tracking" for tc in body["tool_calls"])
    assert "facts" in body

    # Grounded AI support delay reason query
    sup_delay = await client.post(
        "/api/support/ask",
        headers={"Authorization": f"Bearer {cust_token}"},
        json={"question": "Why is my order late?", "order_id": order_id},
    )
    assert sup_delay.status_code == 200
    assert any(tc["tool_name"] == "classify_delay_reason" for tc in sup_delay.json()["tool_calls"])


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


@pytest.mark.asyncio
async def test_support_intent_specific_fallback_and_tool_validation(
    client: AsyncClient, monkeypatch
):
    from app.config import get_settings

    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    get_settings.cache_clear()

    tag = uuid.uuid4().hex[:8]
    c = await client.post(
        "/api/v1/actors/customers",
        json={"email": f"supfb_{tag}@example.com"},
    )
    cust_token = c.json()["access_token"]
    headers = {"Authorization": f"Bearer {cust_token}"}

    r = await client.post(
        "/api/v1/actors/restaurants",
        json={"email": f"supfbr_{tag}@example.com", "lat": 12.9716, "lng": 77.5946},
    )
    rest_id = r.json()["actor_id"]

    o = await client.post(
        "/api/v1/orders",
        headers=headers,
        json={
            "restaurant_id": rest_id,
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "delivery_address": "12 Fallback St",
            "items": [{"name": "Masala Dosa", "quantity": 2, "price_cents": 11000}],
        },
    )
    assert o.status_code == 201
    order_id = o.json()["id"]

    q_items = await client.post(
        "/api/support/ask",
        headers=headers,
        json={"question": "What did I order?", "order_id": order_id},
    )
    q_pay = await client.post(
        "/api/support/ask",
        headers=headers,
        json={"question": "Is my payment successful?", "order_id": order_id},
    )
    q_pickup = await client.post(
        "/api/support/ask",
        headers=headers,
        json={"question": "Has my food been picked up?", "order_id": order_id},
    )
    q_rider = await client.post(
        "/api/support/ask",
        headers=headers,
        json={"question": "Who is delivering my food?", "order_id": order_id},
    )

    assert q_items.status_code == 200
    assert "Masala Dosa" in q_items.json()["answer"]
    assert "₹220" in q_items.json()["answer"]
    assert "pending" in q_pay.json()["answer"].lower()
    assert "not yet" in q_pickup.json()["answer"].lower()
    assert "no delivery partner" in q_rider.json()["answer"].lower()
    assert (
        len(
            {
                q_items.json()["answer"],
                q_pay.json()["answer"],
                q_pickup.json()["answer"],
                q_rider.json()["answer"],
            }
        )
        == 4
    )
