import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.security import compute_timestamped_webhook_signature
from app.database import get_session_factory
from app.models.dispatch import DispatchOffer, OfferStatus, OrderAssignment
from app.models.order import Order, OrderStatus
from app.models.outbox import OutboxEvent
from app.models.rider import Rider
from app.redis_client import get_redis
from app.services.dispatch_service import (
    offer_order_to_nearest_rider,
)
from app.services.outbox_service import publish_pending_outbox_events


async def _assert_db_invariants(db) -> None:
    dup_assign = await db.execute(
        select(OrderAssignment.order_id, func.count(OrderAssignment.id))
        .where(OrderAssignment.is_active.is_(True))
        .group_by(OrderAssignment.order_id)
        .having(func.count(OrderAssignment.id) > 1)
    )
    assert dup_assign.all() == []

    dup_pending = await db.execute(
        select(DispatchOffer.order_id, func.count(DispatchOffer.id))
        .where(DispatchOffer.status == OfferStatus.PENDING)
        .group_by(DispatchOffer.order_id)
        .having(func.count(DispatchOffer.id) > 1)
    )
    assert dup_pending.all() == []

    bad_riders = await db.execute(
        select(Rider).where(
            (Rider.active_orders_count < 0) | (Rider.active_orders_count > Rider.capacity)
        )
    )
    assert bad_riders.scalars().all() == []


@pytest.mark.asyncio
async def test_50_concurrent_idempotent_orders_and_conflict(client: AsyncClient):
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
    headers = {
        "Authorization": f"Bearer {cust['token']}",
        "Idempotency-Key": f"idem50-{uuid.uuid4().hex}",
    }
    payload = {
        "restaurant_id": rest["id"],
        "delivery_lat": 12.98,
        "delivery_lng": 77.60,
        "items": [{"name": "Dosa", "quantity": 1, "price_cents": 150}],
    }

    responses = await asyncio.gather(
        *(client.post("/api/orders", headers=headers, json=payload) for _ in range(50))
    )
    assert all(r.status_code == 201 for r in responses)
    ids = {r.json()["id"] for r in responses}
    assert len(ids) == 1

    # Reusing same idempotency key with different payload -> 409 Conflict
    diff_payload = {**payload, "delivery_lat": 12.99}
    conflict = await client.post("/api/orders", headers=headers, json=diff_payload)
    assert conflict.status_code == 409


@pytest.mark.asyncio
async def test_100_orders_competing_for_one_rider_capacity_2(client: AsyncClient):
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
    cust_h = {"Authorization": f"Bearer {cust['token']}"}
    rider_h = {"Authorization": f"Bearer {rider['token']}"}

    await client.post(
        f"/api/riders/{rider['id']}/location",
        headers=rider_h,
        json={"lat": 12.9716, "lng": 77.5946, "is_online": True},
    )

    order_ids = []
    for i in range(100):
        resp = await client.post(
            "/api/orders",
            headers={**cust_h, "Idempotency-Key": f"comp100-{uuid.uuid4().hex}-{i}"},
            json={
                "restaurant_id": rest["id"],
                "delivery_lat": 12.98,
                "delivery_lng": 77.60,
                "items": [{"name": "Idli", "quantity": 1, "price_cents": 100}],
                "auto_confirm": True,
            },
        )
        assert resp.status_code == 201
        order_ids.append(uuid.UUID(resp.json()["id"]))

    factory = get_session_factory()
    redis = get_redis()

    async def try_offer(oid: uuid.UUID):
        async with factory() as db:
            return await offer_order_to_nearest_rider(db, redis, oid)

    await asyncio.gather(*(try_offer(oid) for oid in order_ids))

    async with factory() as db:
        await _assert_db_invariants(db)
        rider_row = (
            await db.execute(select(Rider).where(Rider.id == uuid.UUID(rider["id"])))
        ).scalar_one()
        assert rider_row.active_orders_count <= 2
        offers_cnt = (
            await db.execute(
                select(func.count(DispatchOffer.id)).where(
                    DispatchOffer.rider_id == rider_row.id,
                    DispatchOffer.status == OfferStatus.PENDING,
                )
            )
        ).scalar_one()
        assert offers_cnt <= 2

        # Clean up test orders so background worker doesn't offer them to later tests' riders
        from sqlalchemy import update

        await db.execute(
            update(Order).where(Order.id.in_(order_ids)).values(status=OrderStatus.CANCELLED)
        )
        await db.execute(
            update(DispatchOffer)
            .where(
                DispatchOffer.order_id.in_(order_ids),
                DispatchOffer.status == OfferStatus.PENDING,
            )
            .values(status=OfferStatus.EXPIRED)
        )
        await db.execute(
            update(Rider)
            .where(Rider.id == rider_row.id)
            .values(active_orders_count=0, is_online=False)
        )
        await db.commit()


@pytest.mark.asyncio
async def test_offer_expiration_acceptance_races_and_repeated_delivery(client: AsyncClient):
    actors = (
        await client.post(
            "/api/eval/actors",
            json={
                "riders": 2,
                "restaurants": 1,
                "customers": 1,
                "near": {"lat": 13.0827, "lng": 80.2707},
                "rider_capacity": 2,
            },
        )
    ).json()
    cust = actors["customers"][0]
    rest = actors["restaurants"][0]
    r1, r2 = actors["riders"][0], actors["riders"][1]
    cust_h = {"Authorization": f"Bearer {cust['token']}"}
    r1_h = {"Authorization": f"Bearer {r1['token']}"}
    r2_h = {"Authorization": f"Bearer {r2['token']}"}

    await client.post(
        f"/api/riders/{r1['id']}/location",
        headers=r1_h,
        json={"lat": 13.0827, "lng": 80.2707, "is_online": True},
    )
    await client.post(
        f"/api/riders/{r2['id']}/location",
        headers=r2_h,
        json={"lat": 13.0830, "lng": 80.2710, "is_online": True},
    )

    ord_resp = await client.post(
        "/api/orders",
        headers={**cust_h, "Idempotency-Key": f"race-{uuid.uuid4().hex}"},
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 13.09,
            "delivery_lng": 80.28,
            "items": [{"name": "Thali", "quantity": 1, "price_cents": 300}],
            "auto_confirm": True,
        },
    )
    order_id = uuid.UUID(ord_resp.json()["id"])

    factory = get_session_factory()
    redis = get_redis()

    # Offer to nearest rider (or use the PENDING offer already created by live worker)
    async with factory() as db:
        status_str, offer_id = await offer_order_to_nearest_rider(db, redis, order_id)
        assert status_str in ("offered", "offer_already_pending")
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
        else:
            off_row = (
                await db.execute(select(DispatchOffer).where(DispatchOffer.id == offer_id))
            ).scalar_one()
        first_rider_id = str(off_row.rider_id)
        first_h = r1_h if first_rider_id == r1["id"] else r2_h
        second_rider = r2 if first_rider_id == r1["id"] else r1
        second_h = r2_h if first_rider_id == r1["id"] else r1_h

    # Force offer expiration in DB and verify late acceptance commits cleanup & raises 409
    async with factory() as db:
        off = (
            await db.execute(select(DispatchOffer).where(DispatchOffer.id == offer_id))
        ).scalar_one()
        off.expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()

    late_resp = await client.post(
        f"/api/riders/{first_rider_id}/offers/{offer_id}/accept",
        headers=first_h,
    )
    assert late_resp.status_code == 409

    # Cleanup must have been committed: first_rider capacity released, offer EXPIRED
    async with factory() as db:
        await _assert_db_invariants(db)
        off_after = (
            await db.execute(select(DispatchOffer).where(DispatchOffer.id == offer_id))
        ).scalar_one()
        assert off_after.status == OfferStatus.EXPIRED
        r1_row = (
            await db.execute(select(Rider).where(Rider.id == uuid.UUID(first_rider_id)))
        ).scalar_one()
        assert r1_row.active_orders_count == 0

    # Next offer advances to second_rider (or already offered by live worker)
    async with factory() as db:
        status2, offer2_id = await offer_order_to_nearest_rider(db, redis, order_id)
        assert status2 in ("offered", "offer_already_pending")
        if offer2_id is None:
            off2 = (
                await db.execute(
                    select(DispatchOffer).where(
                        DispatchOffer.order_id == order_id,
                        DispatchOffer.status == OfferStatus.PENDING,
                    )
                )
            ).scalar_one()
            offer2_id = off2.id
        else:
            off2 = (
                await db.execute(select(DispatchOffer).where(DispatchOffer.id == offer2_id))
            ).scalar_one()
        assert str(off2.rider_id) == second_rider["id"]

    # Simultaneous acceptance requests for offer2 -> only 1 succeeds
    acc_url = f"/api/riders/{second_rider['id']}/offers/{offer2_id}/accept"
    acc_resps = await asyncio.gather(
        client.post(acc_url, headers=second_h),
        client.post(acc_url, headers=second_h),
        client.post(acc_url, headers=second_h),
    )
    codes = sorted(r.status_code for r in acc_resps)
    assert codes == [200, 409, 409]

    # Transition to PICKED_UP and repeated DELIVERED -> capacity released exactly once
    status_url = f"/api/orders/{order_id}/status"
    assert (
        await client.post(status_url, headers=second_h, json={"status": "PICKED_UP"})
    ).status_code == 200
    d1, d2 = await asyncio.gather(
        client.post(status_url, headers=second_h, json={"status": "DELIVERED"}),
        client.post(status_url, headers=second_h, json={"status": "DELIVERED"}),
    )
    assert d1.status_code == 200
    assert d2.status_code == 200

    async with factory() as db:
        await _assert_db_invariants(db)
        r2_uuid = uuid.UUID(second_rider["id"])
        r2_row = (await db.execute(select(Rider).where(Rider.id == r2_uuid))).scalar_one()
        ord_assign = (
            await db.execute(
                select(OrderAssignment).where(
                    OrderAssignment.order_id == order_id,
                    OrderAssignment.rider_id == r2_uuid,
                )
            )
        ).scalar_one()
        assert ord_assign.is_active is False
        assert ord_assign.released_reason == "delivered"

        pending_r2 = (
            await db.execute(
                select(func.count(DispatchOffer.id)).where(
                    DispatchOffer.rider_id == r2_uuid,
                    DispatchOffer.status == OfferStatus.PENDING,
                )
            )
        ).scalar_one()
        active_r2 = (
            await db.execute(
                select(func.count(OrderAssignment.id)).where(
                    OrderAssignment.rider_id == r2_uuid,
                    OrderAssignment.is_active.is_(True),
                )
            )
        ).scalar_one()
        assert r2_row.active_orders_count == pending_r2 + active_r2


@pytest.mark.asyncio
async def test_outbox_recovery_and_concurrent_webhooks(client: AsyncClient):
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
        headers={**cust_h, "Idempotency-Key": f"whconc-{uuid.uuid4().hex}"},
        json={
            "restaurant_id": rest["id"],
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
            "items": [{"name": "Curry", "quantity": 1, "price_cents": 400}],
        },
    )
    order_id = ord_resp.json()["id"]

    # 10 concurrent identical payment webhooks -> 1 succeeds (200), 9 rejected (409), 0 outbox yet
    wh_body = json.dumps(
        {
            "id": f"evt_conc_{uuid.uuid4().hex[:8]}",
            "type": "payment.succeeded",
            "data": {"order_id": order_id, "amount": 400},
        }
    ).encode("utf-8")
    sig = compute_timestamped_webhook_signature(wh_body)
    resps = await asyncio.gather(
        *(
            client.post(
                "/api/payments/webhook",
                content=wh_body,
                headers={"X-Signature": sig},
            )
            for _ in range(10)
        )
    )
    codes = sorted(r.status_code for r in resps)
    assert codes == [200] + [409] * 9

    factory = get_session_factory()
    async with factory() as db:
        outbox_before_ready = (
            await db.execute(
                select(func.count(OutboxEvent.id)).where(
                    OutboxEvent.aggregate_id == uuid.UUID(order_id)
                )
            )
        ).scalar_one()
        assert outbox_before_ready == 0

    # Restaurant transitions PLACED -> ACCEPTED -> READY -> creates 1 OutboxEvent
    rest_h = {"Authorization": f"Bearer {rest['token']}"}
    assert (
        await client.post(
            f"/api/orders/{order_id}/status", headers=rest_h, json={"status": "ACCEPTED"}
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/orders/{order_id}/status", headers=rest_h, json={"status": "READY"}
        )
    ).status_code == 200

    async with factory() as db:
        outbox_cnt = (
            await db.execute(
                select(func.count(OutboxEvent.id)).where(
                    OutboxEvent.aggregate_id == uuid.UUID(order_id)
                )
            )
        ).scalar_one()
        assert outbox_cnt == 1

    # Simulate unpublished outbox event recovery via relay
    redis = get_redis()
    async with factory() as db:
        ev = OutboxEvent(
            aggregate_type="order",
            aggregate_id=uuid.UUID(order_id),
            event_type="order.ready",
            payload={"order_id": order_id},
        )
        db.add(ev)
        await db.commit()
        published = await publish_pending_outbox_events(db, redis, batch_size=10)
        assert published >= 1
