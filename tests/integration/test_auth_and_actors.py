import uuid

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_register_login_and_rbac(client: AsyncClient):
    tag = uuid.uuid4().hex[:8]
    email = f"cust_{tag}@example.com"
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "password123",
            "full_name": "Test Customer",
            "role": "customer",
        },
    )
    assert reg.status_code == 201

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "password123"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == email

    # Customer cannot post rider location
    forbidden = await client.post(
        "/api/v1/riders/location",
        headers={"Authorization": f"Bearer {token}"},
        json={"lat": 12.97, "lng": 77.59, "is_online": True},
    )
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_eval_actors(client: AsyncClient):
    tag = uuid.uuid4().hex[:8]
    c = await client.post(
        "/api/v1/actors/customers",
        json={"email": f"evc_{tag}@example.com"},
    )
    assert c.status_code == 201
    assert c.json()["role"] == "customer"

    r = await client.post(
        "/api/v1/actors/restaurants",
        json={"email": f"evr_{tag}@example.com", "lat": 12.97, "lng": 77.59},
    )
    assert r.status_code == 201
    assert r.json()["role"] == "restaurant"

    rd = await client.post(
        "/api/v1/actors/riders",
        json={"email": f"evrd_{tag}@example.com", "capacity": 2},
    )
    assert rd.status_code == 201
    assert rd.json()["role"] == "rider"


@pytest.mark.asyncio
async def test_login_allows_synthetic_local_domain(client: AsyncClient):
    tag = uuid.uuid4().hex[:8]
    email = f"demo_{tag}@eval.tomato.local"
    created = await client.post(
        "/api/v1/actors/customers",
        json={"email": email, "password": "TomatoDemoPass1!"},
    )
    assert created.status_code == 201

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "TomatoDemoPass1!"},
    )
    assert login.status_code == 200
    assert login.json()["access_token"]
