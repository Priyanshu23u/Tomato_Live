import uuid

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_rider_location_and_nearby_geo(client: AsyncClient):
    tag = uuid.uuid4().hex[:8]
    rd = await client.post(
        "/api/v1/actors/riders",
        json={"email": f"geord_{tag}@example.com", "capacity": 2},
    )
    rider_id = rd.json()["actor_id"]
    token = rd.json()["access_token"]

    loc = await client.post(
        "/api/v1/riders/location",
        headers={"Authorization": f"Bearer {token}"},
        json={"lat": 12.9716, "lng": 77.5946, "is_online": True},
    )
    assert loc.status_code == 200
    assert loc.json()["is_online"] is True

    nearby = await client.get(
        "/api/v1/riders/nearby",
        params={"lat": 12.972, "lng": 77.595, "radius_km": 5.0},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert nearby.status_code == 200
    ids = [item["rider_id"] for item in nearby.json()]
    assert rider_id in ids

    # Going offline removes rider from nearby results
    off = await client.post(
        "/api/v1/riders/location",
        headers={"Authorization": f"Bearer {token}"},
        json={"lat": 12.9716, "lng": 77.5946, "is_online": False},
    )
    assert off.status_code == 200
    nearby_after = await client.get(
        "/api/v1/riders/nearby",
        params={"lat": 12.972, "lng": 77.595, "radius_km": 5.0},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert rider_id not in [item["rider_id"] for item in nearby_after.json()]
