import uuid
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.metrics import metrics
from app.models.dispatch import DispatchOffer, OfferStatus, OrderAssignment
from app.models.order import Order, OrderStatus
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User
from app.services.rider_service import find_nearby_riders
from app.services.sse_service import publish_order_event


async def assign_order_transactionally(
    db: AsyncSession,
    redis: Redis,
    order_id: uuid.UUID,
) -> tuple[str, uuid.UUID | None]:
    """
    Attempt concurrency-safe assignment of an order to the nearest eligible rider.
    Uses SELECT ... FOR UPDATE on Order and SELECT ... FOR UPDATE SKIP LOCKED on Rider.
    """
    order_res = await db.execute(select(Order).where(Order.id == order_id).with_for_update())
    order = order_res.scalar_one_or_none()
    if order is None:
        return ("not_found", None)
    if order.status != OrderStatus.DISPATCHING:
        return ("not_dispatching", order.assigned_rider_id)

    active_check = await db.execute(
        select(OrderAssignment.id).where(
            OrderAssignment.order_id == order.id,
            OrderAssignment.is_active.is_(True),
        )
    )
    if active_check.scalar_one_or_none() is not None:
        return ("already_assigned", order.assigned_rider_id)

    rest_res = await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
    restaurant = rest_res.scalar_one_or_none()
    if restaurant is None:
        return ("restaurant_missing", None)

    candidates = await find_nearby_riders(
        db, redis, lat=restaurant.lat, lng=restaurant.lng, count=25
    )

    for cand in candidates:
        rider_res = await db.execute(
            select(Rider).where(Rider.id == cand.rider_id).with_for_update(skip_locked=True)
        )
        rider = rider_res.scalar_one_or_none()
        if rider is None:
            continue
        if not rider.is_online or rider.active_orders_count >= rider.capacity:
            continue

        now = datetime.now(UTC)
        rider.active_orders_count += 1
        order.status = OrderStatus.ASSIGNED
        order.assigned_rider_id = rider.id
        order.assigned_at = now

        assignment = OrderAssignment(
            order_id=order.id,
            rider_id=rider.id,
            is_active=True,
            assigned_at=now,
        )
        db.add(assignment)

        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            metrics.inc("dispatch_integrity_conflicts")
            return ("conflict_retry", None)

        if order.confirmed_at is not None:
            latency_ms = (now - order.confirmed_at).total_seconds() * 1000.0
            metrics.observe_ms("dispatch_latency_ms", latency_ms)
        metrics.inc("orders_assigned")

        await publish_order_event(
            redis,
            order.id,
            "order_assigned",
            {
                "status": OrderStatus.ASSIGNED.value,
                "rider_id": str(rider.id),
                "rider_lat": rider.last_lat,
                "rider_lng": rider.last_lng,
            },
        )
        return ("assigned", rider.id)

    # No rider available right now
    order.dispatch_attempts += 1
    await db.commit()
    return ("no_rider_available", None)


async def create_dispatch_offer(
    db: AsyncSession,
    order_id: uuid.UUID,
    rider_id: uuid.UUID,
) -> DispatchOffer:
    settings = get_settings()
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.DISPATCH_OFFER_TTL_SECONDS)
    offer = DispatchOffer(
        order_id=order_id,
        rider_id=rider_id,
        status=OfferStatus.PENDING,
        expires_at=expires_at,
    )
    db.add(offer)
    await db.commit()
    await db.refresh(offer)
    return offer


async def accept_dispatch_offer(
    db: AsyncSession,
    redis: Redis,
    offer_id: uuid.UUID,
    user: User,
) -> DispatchOffer:
    rider_res = await db.execute(select(Rider).where(Rider.user_id == user.id))
    rider = rider_res.scalar_one_or_none()
    if rider is None:
        raise NotFoundError("Rider profile not found")

    offer_res = await db.execute(
        select(DispatchOffer).where(DispatchOffer.id == offer_id).with_for_update()
    )
    offer = offer_res.scalar_one_or_none()
    if offer is None:
        raise NotFoundError("Offer not found")
    if offer.rider_id != rider.id:
        raise ForbiddenError("Offer belongs to another rider")

    now = datetime.now(UTC)
    if offer.status != OfferStatus.PENDING:
        raise ConflictError(f"Offer is already {offer.status.value}")
    if offer.expires_at <= now:
        offer.status = OfferStatus.EXPIRED
        offer.responded_at = now
        await db.commit()
        raise ConflictError("Offer has expired")

    order_res = await db.execute(select(Order).where(Order.id == offer.order_id).with_for_update())
    order = order_res.scalar_one_or_none()
    if order is None or order.status != OrderStatus.DISPATCHING:
        offer.status = OfferStatus.EXPIRED
        offer.responded_at = now
        await db.commit()
        raise ConflictError("Order is no longer available for dispatch")

    locked_rider_res = await db.execute(select(Rider).where(Rider.id == rider.id).with_for_update())
    locked_rider = locked_rider_res.scalar_one()
    if locked_rider.active_orders_count >= locked_rider.capacity:
        raise ConflictError("Rider is at full capacity")

    locked_rider.active_orders_count += 1
    offer.status = OfferStatus.ACCEPTED
    offer.responded_at = now
    order.status = OrderStatus.ASSIGNED
    order.assigned_rider_id = locked_rider.id
    order.assigned_at = now
    db.add(
        OrderAssignment(
            order_id=order.id,
            rider_id=locked_rider.id,
            is_active=True,
            assigned_at=now,
        )
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Order already assigned") from exc

    await db.refresh(offer)
    await publish_order_event(
        redis,
        order.id,
        "order_assigned",
        {"status": OrderStatus.ASSIGNED.value, "rider_id": str(locked_rider.id)},
    )
    return offer


async def expire_stale_offers(db: AsyncSession) -> int:
    now = datetime.now(UTC)
    res = await db.execute(
        select(DispatchOffer)
        .where(
            DispatchOffer.status == OfferStatus.PENDING,
            DispatchOffer.expires_at <= now,
        )
        .with_for_update(skip_locked=True)
    )
    offers = res.scalars().all()
    for offer in offers:
        offer.status = OfferStatus.EXPIRED
        offer.responded_at = now
    if offers:
        await db.commit()
    return len(offers)
