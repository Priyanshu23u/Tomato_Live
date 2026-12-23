import asyncio
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.database import get_session_factory
from app.models.dispatch import OrderAssignment
from app.models.rider import Rider
from app.redis_client import get_redis
from app.services.dispatch_service import assign_order_transactionally


@pytest.mark.asyncio
async def test_concurrent_dispatch_no_double_assignment_and_capacity_safe(client: AsyncClient):
    tag = uuid.uuid4().hex[:8]
    c = await client.post(
        "/api/v1/actors/customers",
        json={"email": f"concc_{tag}@example.com"},
    )
    cust_token = c.json()["access_token"]

    r = await client.post(
        "/api/v1/actors/restaurants",
        json={"email": f"concr_{tag}@example.com", "lat": 12.9716, "lng": 77.5946},
    )
    rest_id = r.json()["actor_id"]

    # Create 2 riders with capacity=2 each (total capacity = 4)
    rider_ids = []
    for i in range(2):
        rd = await client.post(
            "/api/v1/actors/riders",
            json={"email": f"concrd_{tag}_{i}@example.com", "capacity": 2},
        )
        rider_ids.append(uuid.UUID(rd.json()["actor_id"]))
        loc = await client.post(
            "/api/v1/riders/location",
            headers={"Authorization": f"Bearer {rd.json()['access_token']}"},
            json={"lat": 12.9716, "lng": 77.5946, "is_online": True},
        )
        assert loc.status_code == 200

    # Create 6 orders in DISPATCHING state
    order_ids = []
    for i in range(6):
        o = await client.post(
            "/api/v1/orders",
            headers={"Authorization": f"Bearer {cust_token}"},
            json={
                "restaurant_id": rest_id,
                "delivery_lat": 12.98,
                "delivery_lng": 77.60,
                "delivery_address": f"{i} Race Rd",
                "items": [{"name": "Taco", "quantity": 1, "price_cents": 400}],
                "auto_confirm": True,
            },
        )
        assert o.status_code == 201
        order_ids.append(uuid.UUID(o.json()["id"]))

    factory = get_session_factory()
    redis = get_redis()

    # Race 12 concurrent assignment attempts (each order twice) against the 2 riders
    async def attempt(oid: uuid.UUID):
        async with factory() as db:
            return await assign_order_transactionally(db, redis, oid)

    tasks = [attempt(oid) for oid in order_ids for _ in range(2)]
    await asyncio.gather(*tasks)

    # Verify DB invariants:
    # 1) No order has > 1 active assignment
    # 2) No rider has active_orders_count > capacity
    # 3) At most 4 orders assigned (since 2 riders * capacity 2 = 4)
    async with factory() as db:
        dup_res = await db.execute(
            select(OrderAssignment.order_id, func.count(OrderAssignment.id))
            .where(
                OrderAssignment.order_id.in_(order_ids),
                OrderAssignment.is_active.is_(True),
            )
            .group_by(OrderAssignment.order_id)
            .having(func.count(OrderAssignment.id) > 1)
        )
        assert dup_res.all() == []

        riders_res = await db.execute(select(Rider).where(Rider.id.in_(rider_ids)))
        total_active = 0
        for rider in riders_res.scalars().all():
            assert rider.active_orders_count <= rider.capacity
            total_active += rider.active_orders_count
        assert total_active <= 4
