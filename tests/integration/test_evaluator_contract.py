import json
import time
import uuid

import pytest
from httpx import AsyncClient

from app.core.security import compute_timestamped_webhook_signature


@pytest.mark.asyncio
async def test_evaluator_contract_end_to_end(client: AsyncClient):
    # 1. Provision actors via /api/eval/actors
    actors_resp = await client.post(
        "/api/eval/actors",
        json={
            "riders": 2,
            "restaurants": 1,
            "customers": 1,
            "near": {"lat": 12.9716, "lng": 77.5946},
            "rider_capacity": 2,
        },
    )
    assert actors_resp.status_code == 201
    actors = actors_resp.json()
    assert len(actors["riders"]) == 2
    assert len(actors["restaurants"]) == 1
    assert len(actors["customers"]) == 1
    assert actors["riders"][0]["capacity"] == 2

    cust = actors["customers"][0]
    rest = actors["restaurants"][0]
    rider = actors["riders"][0]
    cust_h = {"Authorization": f"Bearer {cust['token']}"}
    rest_h = {"Authorization": f"Bearer {rest['token']}"}
    rider_h = {"Authorization": f"Bearer {rider['token']}"}

    # 2. POST /api/orders requires Idempotency-Key
    no_idem = await client.post(
        "/api/orders",
        headers=cust_h,
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Biryani", "quantity": 1, "price_cents": 250}],
        },
    )
    assert no_idem.status_code == 400

    # 3. Create order with Idempotency-Key
    idem_key = f"eval-ord-{uuid.uuid4().hex[:8]}"
    ord_resp = await client.post(
        "/api/orders",
        headers={**cust_h, "Idempotency-Key": idem_key},
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Biryani", "quantity": 1, "price_cents": 250}],
        },
    )
    assert ord_resp.status_code == 201
    order_data = ord_resp.json()
    order_id = order_data["id"]
    assert order_data["status"] == "PLACED"
    assert order_data["total"] == 250

    # 4. Unpaid order cannot transition to ACCEPTED or READY
    bad_status = await client.post(
        f"/api/orders/{order_id}/status",
        headers=rest_h,
        json={"status": "ACCEPTED"},
    )
    assert bad_status.status_code == 409

    # 5. Payment webhook security checks (t=...,v1=...)
    wh_body = json.dumps(
        {
            "id": f"evt_{uuid.uuid4().hex[:8]}",
            "type": "payment.succeeded",
            "data": {"order_id": order_id, "amount": 250},
        }
    ).encode("utf-8")

    # Missing / malformed / stale / future / wrong-amount
    assert (await client.post("/api/payments/webhook", content=wh_body)).status_code == 401
    assert (
        await client.post(
            "/api/payments/webhook",
            content=wh_body,
            headers={"X-Signature": "bad_format"},
        )
    ).status_code == 401

    stale_sig = compute_timestamped_webhook_signature(wh_body, timestamp=int(time.time()) - 1000)
    assert (
        await client.post(
            "/api/payments/webhook",
            content=wh_body,
            headers={"X-Signature": stale_sig},
        )
    ).status_code == 401

    future_sig = compute_timestamped_webhook_signature(wh_body, timestamp=int(time.time()) + 600)
    assert (
        await client.post(
            "/api/payments/webhook",
            content=wh_body,
            headers={"X-Signature": future_sig},
        )
    ).status_code == 401

    wrong_amt_body = json.dumps(
        {
            "id": f"evt_wrong_{uuid.uuid4().hex[:8]}",
            "type": "payment.succeeded",
            "data": {"order_id": order_id, "amount": 999},
        }
    ).encode("utf-8")
    wrong_amt_sig = compute_timestamped_webhook_signature(wrong_amt_body)
    assert (
        await client.post(
            "/api/payments/webhook",
            content=wrong_amt_body,
            headers={"X-Signature": wrong_amt_sig},
        )
    ).status_code == 400

    # Valid payment webhook updates payment_status=SUCCEEDED and keeps status=PLACED
    valid_sig = compute_timestamped_webhook_signature(wh_body)
    ok_wh = await client.post(
        "/api/payments/webhook",
        content=wh_body,
        headers={"X-Signature": valid_sig},
    )
    assert ok_wh.status_code == 200
    assert ok_wh.json()["order_status"] == "PLACED"
    assert ok_wh.json()["payment_status"] == "SUCCEEDED"

    # Replayed same event_id -> 409 PAYMENT_EVENT_REPLAYED
    replay_wh = await client.post(
        "/api/payments/webhook",
        content=wh_body,
        headers={"X-Signature": valid_sig},
    )
    assert replay_wh.status_code == 409
    assert "PAYMENT_EVENT_REPLAYED" in replay_wh.json()["detail"]

    # Different event_id for already-paid order -> 409 PAYMENT_EVENT_REPLAYED
    dup_evt_body = json.dumps(
        {
            "id": f"evt_dup_{uuid.uuid4().hex[:8]}",
            "type": "payment.succeeded",
            "data": {"order_id": order_id, "amount": 250},
        }
    ).encode("utf-8")
    dup_sig = compute_timestamped_webhook_signature(dup_evt_body)
    dup_wh = await client.post(
        "/api/payments/webhook",
        content=dup_evt_body,
        headers={"X-Signature": dup_sig},
    )
    assert dup_wh.status_code == 409
    assert "PAYMENT_EVENT_REPLAYED" in dup_wh.json()["detail"]

    # Cannot skip ACCEPTED to READY directly from PLACED
    skip_rdy = await client.post(
        f"/api/orders/{order_id}/status",
        headers=rest_h,
        json={"status": "READY"},
    )
    assert skip_rdy.status_code == 409

    # Restaurant transitions: PLACED -> ACCEPTED -> READY
    acc_ord = await client.post(
        f"/api/orders/{order_id}/status",
        headers=rest_h,
        json={"status": "ACCEPTED"},
    )
    assert acc_ord.status_code == 200 and acc_ord.json()["status"] == "ACCEPTED"
    rdy_ord = await client.post(
        f"/api/orders/{order_id}/status",
        headers=rest_h,
        json={"status": "READY"},
    )
    assert rdy_ord.status_code == 200 and rdy_ord.json()["status"] == "READY"

    # 6. Rider location ping
    loc_resp = await client.post(
        f"/api/riders/{rider['id']}/location",
        headers=rider_h,
        json={"lat": 12.9716, "lng": 77.5946, "is_online": True},
    )
    assert loc_resp.status_code == 200
