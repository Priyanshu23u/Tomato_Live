import uuid
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import and_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.metrics import metrics
from app.models.dispatch import DispatchOffer, OfferStatus, OrderAssignment
from app.models.order import Order, OrderStatus
from app.models.outbox import OutboxEvent
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.services.batching_service import evaluate_batch_feasibility
from app.services.outbox_service import publish_pending_outbox_events
from app.services.rider_service import find_nearby_riders
from app.services.sse_service import publish_order_event
from app.services.surge_service import compute_surge_snapshot


async def _db_clock_now(db: AsyncSession) -> datetime:
    """Return continuously advancing PostgreSQL wall-clock time (clock_timestamp)."""
    res = await db.execute(text("SELECT clock_timestamp()"))
    return res.scalar_one()


async def offer_order_to_nearest_rider(
    db: AsyncSession,
    redis: Redis,
    order_id: uuid.UUID,
) -> tuple[str, uuid.UUID | None]:
    """
    Create a PENDING DispatchOffer for the nearest eligible rider and reserve capacity.
    Consistent lock order: Order -> Rider (FOR UPDATE SKIP LOCKED).
    """
    settings = get_settings()

    order_res = await db.execute(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    order = order_res.scalar_one_or_none()
    if order is None:
        return ("not_found", None)
    if order.status not in (OrderStatus.READY, OrderStatus.DISPATCHING):
        return ("not_dispatchable", order.assigned_rider_id)

    active_assign = await db.execute(
        select(OrderAssignment.id).where(
            OrderAssignment.order_id == order.id,
            OrderAssignment.is_active.is_(True),
        )
    )
    if active_assign.scalar_one_or_none() is not None:
        return ("already_assigned", order.assigned_rider_id)

    pending_offer = await db.execute(
        select(DispatchOffer.id).where(
            DispatchOffer.order_id == order.id,
            DispatchOffer.status == OfferStatus.PENDING,
        )
    )
    if pending_offer.scalar_one_or_none() is not None:
        return ("offer_already_pending", None)

    rest_res = await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
    restaurant = rest_res.scalar_one_or_none()
    if restaurant is None:
        return ("restaurant_missing", None)

    search_radius = settings.DISPATCH_SEARCH_RADIUS_KM
    if settings.SURGE_ENABLED:
        surge = await compute_surge_snapshot(db)
        search_radius = surge["effective_search_radius_km"]
        if surge["surge_active"]:
            metrics.inc("surge_expanded_dispatches")

    candidates = await find_nearby_riders(
        db, redis, lat=restaurant.lat, lng=restaurant.lng, radius_km=search_radius, count=100
    )

    # Exclude riders who already had an EXPIRED or REJECTED offer for this order first
    tried_res = await db.execute(
        select(DispatchOffer.rider_id).where(DispatchOffer.order_id == order.id)
    )
    tried_ids = {row[0] for row in tried_res.all()}
    untried = [c for c in candidates if c.rider_id not in tried_ids]
    ordered_candidates = untried if untried else candidates

    db_now = await _db_clock_now(db)
    expires_at = db_now + timedelta(seconds=settings.DISPATCH_OFFER_TTL_SECONDS)

    for cand in ordered_candidates:
        rider_res = await db.execute(
            select(Rider)
            .where(Rider.id == cand.rider_id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        rider = rider_res.scalar_one_or_none()
        if rider is None:
            continue
        if not rider.is_online or rider.active_orders_count >= rider.capacity:
            continue

        # Bonus 2: Route-aware batching check when rider already has an active order
        new_route = list(rider.route_sequence or [])
        if rider.active_orders_count > 0:
            if not settings.BATCHING_ENABLED:
                # Batching disabled: allow if capacity > 1
                pass
            else:
                r_lat = rider.last_lat if rider.last_lat is not None else cand.lat
                r_lng = rider.last_lng if rider.last_lng is not None else cand.lng
                feasible, _detour, best_seq = evaluate_batch_feasibility(
                    rider_lat=r_lat,
                    rider_lng=r_lng,
                    existing_stops=new_route,
                    new_pickup_lat=restaurant.lat,
                    new_pickup_lng=restaurant.lng,
                    new_dropoff_lat=order.delivery_lat,
                    new_dropoff_lng=order.delivery_lng,
                    new_order_id=str(order.id),
                )
                if not feasible:
                    continue
                new_route = best_seq
        else:
            new_route = [
                {
                    "order_id": str(order.id),
                    "type": "pickup",
                    "lat": restaurant.lat,
                    "lng": restaurant.lng,
                },
                {
                    "order_id": str(order.id),
                    "type": "dropoff",
                    "lat": order.delivery_lat,
                    "lng": order.delivery_lng,
                },
            ]

        # Reserve capacity atomically
        rider.active_orders_count += 1
        rider.route_sequence = new_route
        offer = DispatchOffer(
            order_id=order.id,
            rider_id=rider.id,
            status=OfferStatus.PENDING,
            expires_at=expires_at,
        )
        db.add(offer)

        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            metrics.inc("dispatch_integrity_conflicts")
            return ("conflict_retry", None)

        if order.confirmed_at is not None:
            latency_ms = (db_now - order.confirmed_at).total_seconds() * 1000.0
            metrics.observe_ms("ready_to_first_offer_ms", max(0.0, latency_ms))
        metrics.inc("offers_created")

        try:
            await publish_order_event(
                redis,
                order.id,
                "offer_created",
                {
                    "offer_id": str(offer.id),
                    "rider_id": str(rider.id),
                    "expires_at": expires_at.isoformat(),
                },
            )
        except Exception:
            pass
        return ("offered", offer.id)

    order.dispatch_attempts += 1
    await db.commit()
    return ("no_rider_available", None)


async def assign_order_transactionally(
    db: AsyncSession,
    redis: Redis,
    order_id: uuid.UUID,
) -> tuple[str, uuid.UUID | None]:
    """
    Direct transactional assignment helper (used for immediate-assignment concurrency tests).
    Consistent lock order: Order -> Rider (FOR UPDATE SKIP LOCKED).
    """
    settings = get_settings()
    order_res = await db.execute(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    order = order_res.scalar_one_or_none()
    if order is None:
        return ("not_found", None)
    if order.status not in (OrderStatus.READY, OrderStatus.DISPATCHING):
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
        db,
        redis,
        lat=restaurant.lat,
        lng=restaurant.lng,
        radius_km=settings.DISPATCH_SEARCH_RADIUS_KM,
        count=100,
    )

    for cand in candidates:
        rider_res = await db.execute(
            select(Rider)
            .where(Rider.id == cand.rider_id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        rider = rider_res.scalar_one_or_none()
        if rider is None:
            continue
        if not rider.is_online or rider.active_orders_count >= rider.capacity:
            continue

        now = datetime.now(UTC)
        rider.active_orders_count += 1
        order.status = OrderStatus.ACCEPTED
        order.assigned_rider_id = rider.id
        order.assigned_at = now

        db.add(
            OrderAssignment(
                order_id=order.id,
                rider_id=rider.id,
                is_active=True,
                assigned_at=now,
            )
        )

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

        try:
            await publish_order_event(
                redis,
                order.id,
                "order_assigned",
                {
                    "status": OrderStatus.ACCEPTED.value,
                    "rider_id": str(rider.id),
                    "rider_lat": rider.last_lat,
                    "rider_lng": rider.last_lng,
                },
            )
        except Exception:
            pass
        return ("assigned", rider.id)

    order.dispatch_attempts += 1
    await db.commit()
    return ("no_rider_available", None)


async def get_pending_offers_for_rider(
    db: AsyncSession,
    user: User,
    target_rider_id: uuid.UUID | None = None,
) -> list[DispatchOffer]:
    res = await db.execute(select(Rider).where(Rider.user_id == user.id))
    rider = res.scalar_one_or_none()
    if rider is None and user.role == UserRole.ADMIN and target_rider_id is not None:
        res = await db.execute(select(Rider).where(Rider.id == target_rider_id))
        rider = res.scalar_one_or_none()
    if rider is None:
        raise NotFoundError("Rider profile not found")
    if target_rider_id is not None and rider.id != target_rider_id and user.role != UserRole.ADMIN:
        raise ForbiddenError("Cannot view offers for another rider")

    db_now = await _db_clock_now(db)
    offers_res = await db.execute(
        select(DispatchOffer)
        .where(
            DispatchOffer.rider_id == rider.id,
            DispatchOffer.status == OfferStatus.PENDING,
            DispatchOffer.expires_at > db_now,
        )
        .order_by(DispatchOffer.created_at.asc())
    )
    return list(offers_res.scalars().all())


async def accept_dispatch_offer(
    db: AsyncSession,
    redis: Redis,
    offer_id: uuid.UUID,
    user: User,
    target_rider_id: uuid.UUID | None = None,
) -> DispatchOffer:
    """
    Accept a PENDING DispatchOffer.
    Consistent lock order: Order -> DispatchOffer -> Rider.
    """
    rider_res = await db.execute(select(Rider).where(Rider.user_id == user.id))
    caller_rider = rider_res.scalar_one_or_none()
    if caller_rider is None and user.role == UserRole.ADMIN and target_rider_id is not None:
        r2 = await db.execute(select(Rider).where(Rider.id == target_rider_id))
        caller_rider = r2.scalar_one_or_none()
    if caller_rider is None:
        raise NotFoundError("Rider profile not found")
    if (
        target_rider_id is not None
        and caller_rider.id != target_rider_id
        and user.role != UserRole.ADMIN
    ):
        raise ForbiddenError("Cannot accept offer for another rider")

    # Peek order_id first so we can acquire locks in Order -> DispatchOffer -> Rider order
    peek_res = await db.execute(select(DispatchOffer.order_id).where(DispatchOffer.id == offer_id))
    order_id = peek_res.scalar_one_or_none()
    if order_id is None:
        raise NotFoundError("Offer not found")

    order_res = await db.execute(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    order = order_res.scalar_one_or_none()

    offer_res = await db.execute(
        select(DispatchOffer)
        .where(DispatchOffer.id == offer_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    offer = offer_res.scalar_one_or_none()
    if offer is None:
        raise NotFoundError("Offer not found")
    if offer.rider_id != caller_rider.id:
        raise ForbiddenError("Offer belongs to another rider")

    locked_rider_res = await db.execute(
        select(Rider)
        .where(Rider.id == offer.rider_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_rider = locked_rider_res.scalar_one()

    db_now = await _db_clock_now(db)
    if offer.status != OfferStatus.PENDING:
        raise ConflictError(f"Offer is already {offer.status.value}")

    # Late acceptance check against DB wall-clock time AFTER locking
    if offer.expires_at <= db_now:
        offer.status = OfferStatus.EXPIRED
        offer.responded_at = db_now
        if locked_rider.active_orders_count > 0:
            locked_rider.active_orders_count -= 1
        locked_rider.route_sequence = [
            s
            for s in (locked_rider.route_sequence or [])
            if s.get("order_id") != str(offer.order_id)
        ]
        if order is not None and order.status in (OrderStatus.READY, OrderStatus.DISPATCHING):
            db.add(
                OutboxEvent(
                    aggregate_type="order",
                    aggregate_id=order.id,
                    event_type="order.ready",
                    payload={"order_id": str(order.id)},
                )
            )
        # Commit expiration cleanup BEFORE raising 409 so it is never rolled back
        await db.commit()
        raise ConflictError("Offer has expired")

    if (
        order is None
        or order.payment_status != "SUCCEEDED"
        or order.status not in (OrderStatus.READY, OrderStatus.DISPATCHING)
    ):
        offer.status = OfferStatus.EXPIRED
        offer.responded_at = db_now
        if locked_rider.active_orders_count > 0:
            locked_rider.active_orders_count -= 1
        await db.commit()
        raise ConflictError("Order is no longer available for dispatch")

    # Capacity was already reserved when PENDING offer was created; verify invariant
    if locked_rider.active_orders_count > locked_rider.capacity:
        raise ConflictError("Rider is at full capacity")

    offer.status = OfferStatus.ACCEPTED
    offer.responded_at = db_now
    if order.status == OrderStatus.DISPATCHING:
        order.status = OrderStatus.READY
    order.assigned_rider_id = locked_rider.id
    order.assigned_at = db_now
    db.add(
        OrderAssignment(
            order_id=order.id,
            rider_id=locked_rider.id,
            is_active=True,
            assigned_at=db_now,
        )
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Order already assigned") from exc

    await db.refresh(offer)
    if order.confirmed_at is not None:
        latency_ms = (db_now - order.confirmed_at).total_seconds() * 1000.0
        metrics.observe_ms("dispatch_latency_ms", max(0.0, latency_ms))
    metrics.inc("orders_assigned")

    try:
        await publish_order_event(
            redis,
            order.id,
            "order_accepted",
            {
                "status": OrderStatus.ACCEPTED.value,
                "rider_id": str(locked_rider.id),
                "rider_lat": locked_rider.last_lat,
                "rider_lng": locked_rider.last_lng,
            },
        )
    except Exception:
        pass
    return offer


async def expire_stale_offers(db: AsyncSession, redis: Redis | None = None) -> int:
    """Expire PENDING offers past expires_at, release capacity, and re-enqueue order."""
    db_now = await _db_clock_now(db)
    res = await db.execute(
        select(DispatchOffer)
        .where(
            DispatchOffer.status == OfferStatus.PENDING,
            DispatchOffer.expires_at <= db_now,
        )
        .order_by(DispatchOffer.order_id.asc())
        .with_for_update(skip_locked=True)
    )
    offers = res.scalars().all()
    if not offers:
        return 0

    rider_ids = sorted({o.rider_id for o in offers})
    riders_res = await db.execute(
        select(Rider)
        .where(Rider.id.in_(rider_ids))
        .order_by(Rider.id.asc())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    rider_map = {r.id: r for r in riders_res.scalars().all()}

    for offer in offers:
        offer.status = OfferStatus.EXPIRED
        offer.responded_at = db_now
        rider = rider_map.get(offer.rider_id)
        if rider is not None:
            if rider.active_orders_count > 0:
                rider.active_orders_count -= 1
            rider.route_sequence = [
                s for s in (rider.route_sequence or []) if s.get("order_id") != str(offer.order_id)
            ]
        db.add(
            OutboxEvent(
                aggregate_type="order",
                aggregate_id=offer.order_id,
                event_type="order.ready",
                payload={"order_id": str(offer.order_id)},
            )
        )
        metrics.inc("offers_expired")

    await db.commit()
    if redis is not None:
        try:
            await publish_pending_outbox_events(db, redis, batch_size=len(offers))
        except Exception:
            pass
    return len(offers)


async def reconcile_stranded_orders(db: AsyncSession) -> int:
    """
    Safety net: find READY/DISPATCHING orders >10s old with no PENDING offer,
    no active OrderAssignment, and no PENDING OutboxEvent, and create OutboxEvents.
    """
    db_now = await _db_clock_now(db)
    cutoff = db_now - timedelta(seconds=10)

    pending_offers_sq = select(DispatchOffer.order_id).where(
        DispatchOffer.status == OfferStatus.PENDING
    )
    active_assign_sq = select(OrderAssignment.order_id).where(OrderAssignment.is_active.is_(True))
    pending_outbox_sq = select(OutboxEvent.aggregate_id).where(OutboxEvent.status == "PENDING")

    res = await db.execute(
        select(Order.id)
        .where(
            Order.status.in_([OrderStatus.READY, OrderStatus.DISPATCHING]),
            and_(Order.confirmed_at.is_not(None), Order.confirmed_at <= cutoff),
            Order.id.not_in(pending_offers_sq),
            Order.id.not_in(active_assign_sq),
            Order.id.not_in(pending_outbox_sq),
        )
        .limit(50)
    )
    stranded_ids = [row[0] for row in res.all()]
    for oid in stranded_ids:
        db.add(
            OutboxEvent(
                aggregate_type="order",
                aggregate_id=oid,
                event_type="order.ready",
                payload={"order_id": str(oid)},
            )
        )
    if stranded_ids:
        await db.commit()
        metrics.inc("orders_reconciled", len(stranded_ids))
    return len(stranded_ids)
