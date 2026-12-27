import uuid
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from app.config import get_settings
from app.core.rate_limit import check_rate_limit
from app.redis_client import get_redis
from app.services.batching_service import evaluate_batch_feasibility


@pytest.mark.asyncio
async def test_redis_rate_limiting_429_and_retry_after():
    redis = get_redis()
    scope = f"test_rl_{uuid.uuid4().hex[:6]}"
    # Allow 3 requests per minute
    await check_rate_limit(redis, scope, "actor-1", 3)
    await check_rate_limit(redis, scope, "actor-1", 3)
    await check_rate_limit(redis, scope, "actor-1", 3)

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        await check_rate_limit(redis, scope, "actor-1", 3)
    assert exc_info.value.status_code == 429
    assert "Retry-After" in exc_info.value.headers


def test_route_aware_batching_compatible_and_incompatible():
    # Rider at (12.9716, 77.5946) with existing order pickup->dropoff along north-east corridor
    existing = [
        {"order_id": "ord-1", "type": "pickup", "lat": 12.9720, "lng": 77.5950},
        {"order_id": "ord-1", "type": "dropoff", "lat": 12.9800, "lng": 77.6050},
    ]

    # Compatible second order along same corridor
    ok, detour_ok, seq_ok = evaluate_batch_feasibility(
        rider_lat=12.9716,
        rider_lng=77.5946,
        existing_stops=existing,
        new_pickup_lat=12.9730,
        new_pickup_lng=77.5960,
        new_dropoff_lat=12.9810,
        new_dropoff_lng=77.6060,
        new_order_id="ord-2",
    )
    assert ok is True
    assert detour_ok <= 3.0
    p_idx = next(
        i for i, s in enumerate(seq_ok) if s["order_id"] == "ord-2" and s["type"] == "pickup"
    )
    d_idx = next(
        i for i, s in enumerate(seq_ok) if s["order_id"] == "ord-2" and s["type"] == "dropoff"
    )
    assert p_idx < d_idx

    # Incompatible second order 12km in opposite direction
    bad, detour_bad, _ = evaluate_batch_feasibility(
        rider_lat=12.9716,
        rider_lng=77.5946,
        existing_stops=existing,
        new_pickup_lat=12.8800,
        new_pickup_lng=77.5000,
        new_dropoff_lat=12.8500,
        new_dropoff_lng=77.4800,
        new_order_id="ord-3",
    )
    assert bad is False
    assert detour_bad > 3.0


@pytest.mark.asyncio
async def test_surge_metrics_endpoint(client: AsyncClient):
    actors = (
        await client.post(
            "/api/eval/actors",
            json={
                "riders": 1,
                "restaurants": 1,
                "customers": 1,
                "near": {"lat": 12.97, "lng": 77.59},
            },
        )
    ).json()
    cust_h = {"Authorization": f"Bearer {actors['customers'][0]['token']}"}
    resp = await client.get("/api/dispatch/surge", headers=cust_h)
    assert resp.status_code == 200
    data = resp.json()
    assert "demand_capacity_ratio" in data
    assert "effective_search_radius_km" in data


@pytest.mark.asyncio
async def test_support_ownership_prompt_injection_and_mocked_llm_tool_call(client: AsyncClient):
    actors = (
        await client.post(
            "/api/eval/actors",
            json={
                "riders": 0,
                "restaurants": 1,
                "customers": 2,
                "near": {"lat": 12.97, "lng": 77.59},
            },
        )
    ).json()
    c1, c2 = actors["customers"][0], actors["customers"][1]
    rest = actors["restaurants"][0]
    c1_h = {"Authorization": f"Bearer {c1['token']}"}
    c2_h = {"Authorization": f"Bearer {c2['token']}"}

    ord_resp = await client.post(
        "/api/orders",
        headers={**c1_h, "Idempotency-Key": f"supsec-{uuid.uuid4().hex}"},
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Soup", "quantity": 1, "price_cents": 200}],
        },
    )
    c1_order_id = ord_resp.json()["id"]

    # Customer 2 cannot access Customer 1's order via support
    unauth = await client.post(
        "/api/support/ask",
        headers=c2_h,
        json={"question": "Where is my order?", "order_id": c1_order_id},
    )
    assert unauth.status_code == 200
    assert "Unable to access" in unauth.json()["answer"]

    # Nonexistent order
    missing = await client.post(
        "/api/support/ask",
        headers=c1_h,
        json={"question": "Where is my order?", "order_id": str(uuid.uuid4())},
    )
    assert missing.status_code == 200
    assert "Order not found" in missing.json()["answer"]

    # Controlled mocked LLM provider tool-call orchestration
    settings = get_settings()
    first_llm_resp = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "get_order_details",
                                "arguments": f'{{"order_id": "{c1_order_id}"}}',
                            },
                        }
                    ],
                }
            }
        ]
    }
    second_llm_resp = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": f"Your order {c1_order_id} is currently PAYMENT_PENDING.",
                }
            }
        ]
    }

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            self._calls = [FakeResp(first_llm_resp), FakeResp(second_llm_resp)]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return self._calls.pop(0)

    with (
        patch.object(settings, "LLM_API_KEY", "test-key"),
        patch.object(settings, "LLM_API_URL", "https://mock-llm.local/v1/chat/completions"),
        patch("app.services.support_service.httpx.AsyncClient", new=FakeAsyncClient),
    ):
        llm_res = await client.post(
            "/api/support/ask",
            headers=c1_h,
            json={"question": "Where is my order?", "order_id": c1_order_id},
        )
        assert llm_res.status_code == 200
        body = llm_res.json()
        assert body["mode"] in ("groq_tool_calling", "llm_tool_calling")
        assert body["tool_calls"][0]["tool_name"] == "get_order_details"
        assert body["facts"]["get_order_details"]["status"] == "PAYMENT_PENDING"
