import asyncio
import uuid
from datetime import timedelta
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text, update

from app.config import get_settings
from app.core.exceptions import ConflictError
from app.database import get_session_factory
from app.models.dispatch import DispatchOffer, OfferStatus, OrderAssignment
from app.models.order import Order, OrderStatus
from app.models.outbox import OutboxEvent
from app.models.rider import Rider
from app.models.user import User
from app.redis_client import get_redis
from app.services.dispatch_service import (
    accept_dispatch_offer,
    offer_order_to_nearest_rider,
)
from app.services.outbox_service import publish_pending_outbox_events


async def assert_exact_capacity_accounting(db, rider_id: uuid.UUID) -> None:
    rider = (
        await db.execute(select(Rider).where(Rider.id == rider_id).with_for_update())
    ).scalar_one()
    pending_offers = (
        await db.execute(
            select(func.count(DispatchOffer.id)).where(
                DispatchOffer.rider_id == rider_id,
                DispatchOffer.status == OfferStatus.PENDING,
            )
        )
    ).scalar_one()
    active_assigns = (
        await db.execute(
            select(func.count(OrderAssignment.id)).where(
                OrderAssignment.rider_id == rider_id,
                OrderAssignment.is_active.is_(True),
            )
        )
    ).scalar_one()
    assert rider.active_orders_count >= 0
    assert rider.active_orders_count <= rider.capacity
    assert rider.active_orders_count == int(pending_offers) + int(active_assigns)


@pytest.mark.asyncio
async def test_lock_wait_wall_clock_expiration_with_clock_timestamp(client: AsyncClient):
    """
    Deterministic test:
    1. Create pending offer expiring in 1.2s.
    2. Another tx locks DispatchOffer row and holds it for 2.0s (past expiration).
    3. accept_dispatch_offer starts BEFORE expiration, blocks on lock, wakes AFTER expiration.
    4. clock_timestamp() rejects acceptance with ConflictError and commits cleanup.
    """
    actors = (
        await client.post(
            "/api/eval/actors",
            json={
                "riders": 1,
                "restaurants": 1,
                "customers": 1,
                "near": {"lat": 12.9716, "lng": 77.5946},
                "rider_capacity": 2,
            },
        )
    ).json()
    cust = actors["customers"][0]
    rest = actors["restaurants"][0]
    rider = actors["riders"][0]
    rider_uuid = uuid.UUID(rider["id"])
    cust_h = {"Authorization": f"Bearer {cust['token']}"}
    rider_h = {"Authorization": f"Bearer {rider['token']}"}

    await client.post(
        f"/api/riders/{rider['id']}/location",
        headers=rider_h,
        json={"lat": 12.9716, "lng": 77.5946, "is_online": True},
    )

    ord_resp = await client.post(
        "/api/orders",
        headers={**cust_h, "Idempotency-Key": f"lockwait-{uuid.uuid4().hex}"},
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Idli", "quantity": 1, "price_cents": 200}],
            "auto_confirm": True,
        },
    )
    order_id = uuid.UUID(ord_resp.json()["id"])

    factory = get_session_factory()
    redis = get_redis()

    # Wait briefly or create offer
    async with factory() as db:
        st, offer_id = await offer_order_to_nearest_rider(db, redis, order_id)
        if offer_id is None:
            off_row = (
                await db.execute(
                    select(DispatchOffer).where(
                        DispatchOffer.order_id == order_id,
                        DispatchOffer.status == OfferStatus.PENDING,
                    )
                )
            ).scalar_one()
            offer_id = off_row.id

        # Set expires_at = clock_timestamp() + 1.2s
        clock_now = (await db.execute(text("SELECT clock_timestamp()"))).scalar_one()
        await db.execute(
            update(DispatchOffer)
            .where(DispatchOffer.id == offer_id)
            .values(expires_at=clock_now + timedelta(seconds=1.2))
        )
        await db.commit()
        rider_row = (await db.execute(select(Rider).where(Rider.id == rider_uuid))).scalar_one()
        rider_user = (
            await db.execute(select(User).where(User.id == rider_row.user_id))
        ).scalar_one()

    lock_acquired = asyncio.Event()

    async def hold_row_lock():
        async with factory() as lock_db:
            await lock_db.execute(
                select(DispatchOffer).where(DispatchOffer.id == offer_id).with_for_update()
            )
            lock_acquired.set()
            await asyncio.sleep(2.0)
            await lock_db.commit()

    async def attempt_accept_before_expiry():
        await lock_acquired.wait()
        async with factory() as acc_db:
            return await accept_dispatch_offer(acc_db, redis, offer_id, rider_user)

    with pytest.raises(ConflictError, match="expired"):
        await asyncio.gather(hold_row_lock(), attempt_accept_before_expiry())

    async with factory() as db:
        off_after = (
            await db.execute(select(DispatchOffer).where(DispatchOffer.id == offer_id))
        ).scalar_one()
        assert off_after.status == OfferStatus.EXPIRED
        await assert_exact_capacity_accounting(db, rider_uuid)


@pytest.mark.asyncio
async def test_surge_expands_search_radius_for_distant_rider(client: AsyncClient):
    """Verify SURGE_ENABLED=true actually matches a rider 10 km away when demand rises."""
    actors = (
        await client.post(
            "/api/eval/actors",
            json={
                "riders": 1,
                "restaurants": 1,
                "customers": 1,
                "near": {"lat": 19.0760, "lng": 72.8777},
                "rider_capacity": 2,
            },
        )
    ).json()
    cust = actors["customers"][0]
    rest = actors["restaurants"][0]
    rider = actors["riders"][0]
    cust_h = {"Authorization": f"Bearer {cust['token']}"}
    rider_h = {"Authorization": f"Bearer {rider['token']}"}

    # Place rider ~10 km north of restaurant (0.09 deg lat ~= 10.0 km) in isolated Mumbai coords
    await client.post(
        f"/api/riders/{rider['id']}/location",
        headers=rider_h,
        json={"lat": 19.1660, "lng": 72.8777, "is_online": True},
    )

    ord_resp = await client.post(
        "/api/orders",
        headers={**cust_h, "Idempotency-Key": f"surge-{uuid.uuid4().hex}"},
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 19.08,
            "delivery_lng": 72.88,
            "items": [{"name": "Pizza", "quantity": 1, "price_cents": 500}],
            "auto_confirm": True,
        },
    )
    order_id = uuid.UUID(ord_resp.json()["id"])
    factory = get_session_factory()
    redis = get_redis()
    settings = get_settings()

    # With SURGE_ENABLED=False (8 km radius), rider at 10 km is NOT matched
    with patch.object(settings, "SURGE_ENABLED", False):
        async with factory() as db:
            st1, _ = await offer_order_to_nearest_rider(db, redis, order_id)
            assert st1 == "no_rider_available"

    # With SURGE_ENABLED=True and threshold=0.0, radius expands to 15 km and matches!
    with (
        patch.object(settings, "SURGE_ENABLED", True),
        patch.object(settings, "SURGE_DEMAND_THRESHOLD", 0.0),
    ):
        async with factory() as db:
            st2, off_id = await offer_order_to_nearest_rider(db, redis, order_id)
            assert st2 == "offered"
            assert off_id is not None

    # Clean up order so it doesn't affect other tests
    async with factory() as db:
        await db.execute(
            update(Order).where(Order.id == order_id).values(status=OrderStatus.CANCELLED)
        )
        await db.execute(
            update(DispatchOffer)
            .where(DispatchOffer.order_id == order_id, DispatchOffer.status == OfferStatus.PENDING)
            .values(status=OfferStatus.EXPIRED)
        )
        await db.execute(
            update(Rider)
            .where(Rider.id == uuid.UUID(rider["id"]))
            .values(active_orders_count=0, is_online=False)
        )
        await db.commit()


@pytest.mark.asyncio
async def test_outbox_survives_temporary_redis_outage(client: AsyncClient):
    """Verify unpublished OutboxEvent retries on Redis failure and succeeds once Redis returns."""
    actors = (
        await client.post(
            "/api/eval/actors",
            json={
                "riders": 0,
                "restaurants": 1,
                "customers": 1,
                "near": {"lat": 12.97, "lng": 77.59},
            },
        )
    ).json()
    cust = actors["customers"][0]
    rest = actors["restaurants"][0]
    cust_h = {"Authorization": f"Bearer {cust['token']}"}

    ord_resp = await client.post(
        "/api/orders",
        headers={**cust_h, "Idempotency-Key": f"outbox-{uuid.uuid4().hex}"},
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Pasta", "quantity": 1, "price_cents": 300}],
            "auto_confirm": True,
        },
    )
    order_id = uuid.UUID(ord_resp.json()["id"])

    factory = get_session_factory()
    redis = get_redis()

    class BrokenRedis:
        async def xadd(self, *args, **kwargs):
            raise ConnectionError("Redis temporarily unavailable")

    async with factory() as db:
        ev = OutboxEvent(
            aggregate_type="order",
            aggregate_id=order_id,
            event_type="order.ready",
            payload={"order_id": str(order_id)},
        )
        db.add(ev)
        await db.commit()
        ev_id = ev.id

        # Fails while Redis is down; status remains PENDING and attempts increments
        cnt_fail = await publish_pending_outbox_events(db, BrokenRedis(), batch_size=10)
        assert cnt_fail == 0
        ev_row = (await db.execute(select(OutboxEvent).where(OutboxEvent.id == ev_id))).scalar_one()
        assert ev_row.status == "PENDING"
        assert ev_row.attempts >= 1

        # Reset next_attempt_at and publish with real Redis
        ev_row.next_attempt_at = ev_row.created_at
        await db.commit()
        cnt_ok = await publish_pending_outbox_events(db, redis, batch_size=10)
        assert cnt_ok >= 1
        ev_after = (
            await db.execute(select(OutboxEvent).where(OutboxEvent.id == ev_id))
        ).scalar_one()
        assert ev_after.status == "PUBLISHED"
