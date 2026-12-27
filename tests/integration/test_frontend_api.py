import uuid
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from api.index import app as vercel_app
from app.config import get_settings


def test_vercel_entrypoint_exports_app():
    assert vercel_app is not None
    assert vercel_app.title == "Tomato Live"


@pytest.mark.asyncio
async def test_static_frontend_and_scoped_api_endpoints(client: AsyncClient):
    # Static frontend pages served
    for page in ("/", "/login.html", "/customer.html", "/tracking.html", "/demo.html"):
        r = await client.get(page)
        assert r.status_code == 200

    # Public registration cannot create admin accounts
    tag = uuid.uuid4().hex[:8]
    admin_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"badadmin_{tag}@example.com",
            "password": "password123",
            "full_name": "Bad Admin",
            "role": "admin",
        },
    )
    assert admin_reg.status_code == 403

    # Provision actors & test scoped endpoints
    actors = (
        await client.post(
            "/api/eval/actors",
            json={
                "riders": 1,
                "restaurants": 1,
                "customers": 1,
                "near": {"lat": 12.9716, "lng": 77.5946},
            },
        )
    ).json()
    cust = actors["customers"][0]
    rest = actors["restaurants"][0]
    rider = actors["riders"][0]
    cust_h = {"Authorization": f"Bearer {cust['token']}"}
    rest_h = {"Authorization": f"Bearer {rest['token']}"}
    rider_h = {"Authorization": f"Bearer {rider['token']}"}

    # Customer cannot access admin overview
    assert (await client.get("/api/admin/overview", headers=cust_h)).status_code == 403

    # List restaurants
    rests = await client.get("/api/restaurants", headers=cust_h)
    assert rests.status_code == 200
    assert any(r["id"] == rest["id"] for r in rests.json()["restaurants"])

    # Create order & test demo pay
    ord_resp = await client.post(
        "/api/orders",
        headers={**cust_h, "Idempotency-Key": f"fe-{tag}"},
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Wrap", "quantity": 1, "price_cents": 250}],
        },
    )
    assert ord_resp.status_code == 201
    oid = ord_resp.json()["id"]

    # Demo pay blocked when DEMO_MODE_ENABLED=False
    settings = get_settings()
    with patch.object(settings, "DEMO_MODE_ENABLED", False):
        assert (await client.post(f"/api/demo/orders/{oid}/pay", headers=cust_h)).status_code == 403

    # Demo pay succeeds on synthetic order (keeps status PLACED); replay returns 409
    with patch.object(settings, "DEMO_MODE_ENABLED", True):
        pay = await client.post(f"/api/demo/orders/{oid}/pay", headers=cust_h)
        assert pay.status_code == 200
        assert pay.json()["order_status"] == "PLACED"
        assert pay.json()["payment_status"] == "SUCCEEDED"
        pay_repeat = await client.post(f"/api/demo/orders/{oid}/pay", headers=cust_h)
        assert pay_repeat.status_code == 409
        # Non-owner (restaurant/other user) cannot trigger demo pay
        assert (await client.post(f"/api/demo/orders/{oid}/pay", headers=rest_h)).status_code == 403

        # Ordinary non-demo registered customer order is rejected by /api/demo/orders/{id}/pay
        reg_resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": f"ordinary_{tag}@example.com",
                "password": "password123",
                "full_name": "Ordinary Customer",
                "role": "customer",
            },
        )
        assert reg_resp.status_code == 201
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"email": f"ordinary_{tag}@example.com", "password": "password123"},
        )
        assert login_resp.status_code == 200
        ord_cust_h = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}
        non_demo_ord = await client.post(
            "/api/orders",
            headers={**ord_cust_h, "Idempotency-Key": f"nondemo-{tag}"},
            json={
                "restaurant_id": rest["id"],
                "delivery_lat": 12.98,
                "delivery_lng": 77.60,
                "items": [{"name": "Salad", "quantity": 1, "price_cents": 200}],
            },
        )
        assert non_demo_ord.status_code == 201
        assert non_demo_ord.json()["is_demo"] is False
        assert (
            await client.post(
                f"/api/demo/orders/{non_demo_ord.json()['id']}/pay", headers=ord_cust_h
            )
        ).status_code == 403

    # Frontend rider offers endpoint returns list cleanly
    rd_offers = await client.get("/api/rider/offers", headers=rider_h)
    assert rd_offers.status_code == 200
    assert "offers" in rd_offers.json()

    # Scoped lists
    c_orders = await client.get("/api/orders", headers=cust_h)
    assert c_orders.status_code == 200
    assert any(o["id"] == oid for o in c_orders.json()["orders"])

    r_orders = await client.get("/api/restaurant/orders", headers=rest_h)
    assert r_orders.status_code == 200
    assert any(o["id"] == oid for o in r_orders.json()["orders"])

    rd_orders = await client.get("/api/rider/orders", headers=rider_h)
    assert rd_orders.status_code == 200
    assert rd_orders.json()["rider"]["id"] == rider["id"]
