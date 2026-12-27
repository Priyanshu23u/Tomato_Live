import hashlib
import json
import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.eta import calculate_dynamic_eta_minutes
from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    InvalidTransitionError,
    NotFoundError,
)
from app.metrics import metrics
from app.models.dispatch import DispatchOffer, OfferStatus, OrderAssignment
from app.models.idempotency import IdempotencyRecord
from app.models.order import VALID_ORDER_TRANSITIONS, Order, OrderStatus
from app.models.outbox import OutboxEvent
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.schemas.order import OrderCreateRequest, OrderResponse, OrderTrackingResponse
from app.services.outbox_service import publish_pending_outbox_events
from app.services.sse_service import publish_order_event


def _hash_payload(data: dict) -> str:
    canonical = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def create_order(
    db: AsyncSession,
    redis: Redis,
    customer: User,
    payload: OrderCreateRequest,
    idempotency_key: str | None = None,
    route_path: str = "/api/orders",
) -> OrderResponse:
    req_hash = _hash_payload(payload.model_dump())
    method = "POST"

    if idempotency_key:
        scoped_idem_key = f"{customer.id}:{idempotency_key}"
        existing = await db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == scoped_idem_key,
                IdempotencyRecord.method == method,
                IdempotencyRecord.path == route_path,
            )
        )
        rec = existing.scalar_one_or_none()
        if rec is not None:
            if rec.request_hash != req_hash:
                raise ConflictError("Idempotency-Key reused with different payload")
            return OrderResponse.model_validate(rec.response_body)
    else:
        scoped_idem_key = None

    rest_res = await db.execute(select(Restaurant).where(Restaurant.id == payload.restaurant_id))
    restaurant = rest_res.scalar_one_or_none()
    if restaurant is None:
        raise NotFoundError("Restaurant not found")
    if not restaurant.is_open:
        raise ConflictError("Restaurant is currently closed")

    if payload.items:
        total_cents = sum(item.quantity * item.price_cents for item in payload.items)
        items_json = [item.model_dump() for item in payload.items]
    elif payload.total is not None:
        total_cents = payload.total
        items_json = [{"name": "Order", "quantity": 1, "price_cents": total_cents}]
    elif payload.amount is not None:
        total_cents = payload.amount
        items_json = [{"name": "Order", "quantity": 1, "price_cents": total_cents}]
    else:
        raise AppError(status_code=422, detail="Order must include items or total")

    now = datetime.now(UTC)
    initial_status = OrderStatus.READY if payload.auto_confirm else OrderStatus.PAYMENT_PENDING
    payment_status = "SUCCEEDED" if payload.auto_confirm else "PENDING"

    order = Order(
        customer_id=customer.id,
        restaurant_id=restaurant.id,
        status=initial_status,
        total_amount_cents=total_cents,
        delivery_lat=payload.delivery_lat,
        delivery_lng=payload.delivery_lng,
        delivery_address=payload.delivery_address,
        items_json=items_json,
        payment_status=payment_status,
        confirmed_at=now if payload.auto_confirm else None,
    )
    db.add(order)
    await db.flush()

    if order.status == OrderStatus.READY:
        db.add(
            OutboxEvent(
                aggregate_type="order",
                aggregate_id=order.id,
                event_type="order.ready",
                payload={"order_id": str(order.id)},
            )
        )

    response_obj = OrderResponse.model_validate(order)

    if scoped_idem_key:
        record = IdempotencyRecord(
            idempotency_key=scoped_idem_key,
            method=method,
            path=route_path,
            request_hash=req_hash,
            status_code=201,
            response_body=response_obj.model_dump(mode="json"),
        )
        db.add(record)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            dup = await db.execute(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.idempotency_key == scoped_idem_key,
                    IdempotencyRecord.method == method,
                    IdempotencyRecord.path == route_path,
                )
            )
            rec = dup.scalar_one_or_none()
            if rec is not None and rec.request_hash == req_hash:
                return OrderResponse.model_validate(rec.response_body)
            raise ConflictError("Idempotency conflict") from exc
    else:
        await db.commit()

    await db.refresh(order)
    metrics.inc("orders_created")

    if order.status == OrderStatus.READY:
        try:
            await publish_pending_outbox_events(db, redis, batch_size=5)
            await publish_order_event(
                redis,
                order.id,
                "order_status",
                {"status": order.status.value, "payment_status": order.payment_status},
            )
        except Exception:
            # Outbox relay will recover unpublished events
            pass

    return OrderResponse.model_validate(order)


async def get_order_for_user(db: AsyncSession, order_id: uuid.UUID, user: User) -> Order:
    result = await db.execute(select(Order).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found")
    if user.role == UserRole.CUSTOMER and order.customer_id != user.id:
        raise ForbiddenError("Cannot access another customer's order")
    if user.role == UserRole.RESTAURANT:
        rest_res = await db.execute(
            select(Restaurant.id).where(
                Restaurant.id == order.restaurant_id,
                Restaurant.owner_id == user.id,
            )
        )
        if rest_res.scalar_one_or_none() is None:
            raise ForbiddenError("Cannot access another restaurant's order")
    if user.role == UserRole.RIDER:
        rider_res = await db.execute(select(Rider.id).where(Rider.user_id == user.id))
        rider_id = rider_res.scalar_one_or_none()
        if rider_id is None or order.assigned_rider_id != rider_id:
            raise ForbiddenError("Cannot access an unassigned order")
    return order


async def _release_order_reservations_and_assignments(
    db: AsyncSession, order_id: uuid.UUID, reason: str
) -> None:
    """
    Release any PENDING DispatchOffer or active OrderAssignment for order_id.
    Consistent lock order: (Order already locked) -> DispatchOffer -> OrderAssignment -> Rider.
    """
    now = datetime.now(UTC)
    rider_ids_to_release: list[uuid.UUID] = []

    offer_res = await db.execute(
        select(DispatchOffer)
        .where(DispatchOffer.order_id == order_id, DispatchOffer.status == OfferStatus.PENDING)
        .with_for_update()
    )
    for offer in offer_res.scalars().all():
        offer.status = OfferStatus.EXPIRED
        offer.responded_at = now
        rider_ids_to_release.append(offer.rider_id)

    assign_res = await db.execute(
        select(OrderAssignment)
        .where(OrderAssignment.order_id == order_id, OrderAssignment.is_active.is_(True))
        .with_for_update()
    )
    for assignment in assign_res.scalars().all():
        assignment.is_active = False
        assignment.completed_at = now
        assignment.released_reason = reason
        rider_ids_to_release.append(assignment.rider_id)

    if rider_ids_to_release:
        riders_res = await db.execute(
            select(Rider)
            .where(Rider.id.in_(set(rider_ids_to_release)))
            .order_by(Rider.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        rider_map = {r.id: r for r in riders_res.scalars().all()}
        for rid in rider_ids_to_release:
            rider = rider_map.get(rid)
            if rider is not None:
                if rider.active_orders_count > 0:
                    rider.active_orders_count -= 1
                rider.route_sequence = [
                    s for s in (rider.route_sequence or []) if s.get("order_id") != str(order_id)
                ]


async def transition_order_status(
    db: AsyncSession,
    redis: Redis,
    order_id: uuid.UUID,
    target_status: OrderStatus,
    actor: User | None = None,
) -> Order:
    result = await db.execute(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    order = result.scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found")

    if actor is not None and actor.role == UserRole.CUSTOMER:
        if order.customer_id != actor.id:
            raise ForbiddenError("Not your order")
        if target_status != OrderStatus.CANCELLED:
            raise ForbiddenError("Customers can only cancel orders")

    if actor is not None and actor.role == UserRole.RESTAURANT:
        rest_res = await db.execute(
            select(Restaurant.id).where(
                Restaurant.id == order.restaurant_id,
                Restaurant.owner_id == actor.id,
            )
        )
        if rest_res.scalar_one_or_none() is None:
            raise ForbiddenError("Cannot manage another restaurant's order")
        if target_status in (OrderStatus.PICKED_UP, OrderStatus.DELIVERED):
            raise ForbiddenError("Restaurants cannot mark orders picked up or delivered")

    if actor is not None and actor.role == UserRole.RIDER:
        rider_res = await db.execute(select(Rider).where(Rider.user_id == actor.id))
        rider = rider_res.scalar_one_or_none()
        if rider is None or order.assigned_rider_id != rider.id:
            raise ForbiddenError("Order is not assigned to this rider")
        if target_status not in (OrderStatus.PICKED_UP, OrderStatus.DELIVERED):
            raise ForbiddenError("Riders can only transition orders to PICKED_UP or DELIVERED")

    if target_status == order.status:
        return order

    if (
        target_status in (OrderStatus.CONFIRMED, OrderStatus.ACCEPTED, OrderStatus.READY)
        and order.payment_status != "SUCCEEDED"
    ):
        raise InvalidTransitionError(f"Unpaid order cannot transition to {target_status.value}")
    if target_status == OrderStatus.PICKED_UP and order.assigned_rider_id is None:
        raise InvalidTransitionError("Cannot pick up an unassigned order")

    allowed = VALID_ORDER_TRANSITIONS.get(order.status, set())
    if target_status not in allowed:
        raise InvalidTransitionError(
            f"Cannot transition order from {order.status.value} to {target_status.value}"
        )

    now = datetime.now(UTC)
    order.status = target_status

    if target_status in (OrderStatus.CONFIRMED, OrderStatus.READY):
        order.confirmed_at = order.confirmed_at or now
        order.payment_status = "SUCCEEDED"
        if target_status == OrderStatus.READY:
            db.add(
                OutboxEvent(
                    aggregate_type="order",
                    aggregate_id=order.id,
                    event_type="order.ready",
                    payload={"order_id": str(order.id)},
                )
            )
    elif target_status == OrderStatus.PICKED_UP:
        order.picked_up_at = now
    elif target_status == OrderStatus.DELIVERED:
        order.delivered_at = now
        await _release_order_reservations_and_assignments(db, order.id, reason="delivered")
        metrics.inc("orders_delivered")
    elif target_status == OrderStatus.CANCELLED:
        order.cancelled_at = now
        await _release_order_reservations_and_assignments(db, order.id, reason="cancelled")
        metrics.inc("orders_cancelled")

    await db.commit()
    await db.refresh(order)

    try:
        if target_status == OrderStatus.READY:
            await publish_pending_outbox_events(db, redis, batch_size=5)
        await publish_order_event(
            redis,
            order.id,
            "order_status",
            {
                "status": order.status.value,
                "assigned_rider_id": (
                    str(order.assigned_rider_id) if order.assigned_rider_id else None
                ),
            },
        )
    except Exception:
        pass
    return order


async def process_payment_webhook(
    db: AsyncSession,
    redis: Redis,
    event_id: str,
    event_type: str,
    order_id: uuid.UUID,
    expected_amount: int | None = None,
    route_path: str = "/api/payments/webhook",
) -> dict:
    existing = await db.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.idempotency_key == event_id,
            IdempotencyRecord.method == "WEBHOOK",
            IdempotencyRecord.path == route_path,
        )
    )
    rec = existing.scalar_one_or_none()
    if rec is not None:
        return {**rec.response_body, "idempotent_replay": True}

    res = await db.execute(select(Order).where(Order.id == order_id).with_for_update())
    order = res.scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found")

    if expected_amount is not None and expected_amount != order.total_amount_cents:
        raise AppError(
            status_code=400,
            detail=(
                f"Payment amount {expected_amount} does not match order total "
                f"{order.total_amount_cents}"
            ),
        )

    now = datetime.now(UTC)
    should_publish = False
    is_success = event_type in ("payment_succeeded", "payment.succeeded")
    is_failure = event_type in ("payment_failed", "payment.failed")

    if is_success:
        if order.payment_status == "SUCCEEDED" or order.payment_event_id is not None:
            # Different event_id for an already-paid order: do not create duplicate side effects
            resp_body = {
                "status": "already_paid",
                "event_id": event_id,
                "order_id": str(order.id),
                "order_status": order.status.value,
            }
        elif order.status in (OrderStatus.CREATED, OrderStatus.PAYMENT_PENDING):
            order.payment_status = "SUCCEEDED"
            order.payment_event_id = event_id
            order.confirmed_at = now
            order.status = OrderStatus.READY
            db.add(
                OutboxEvent(
                    aggregate_type="order",
                    aggregate_id=order.id,
                    event_type="order.ready",
                    payload={"order_id": str(order.id)},
                )
            )
            should_publish = True
            resp_body = {
                "status": "processed",
                "event_id": event_id,
                "order_id": str(order.id),
                "order_status": order.status.value,
            }
        else:
            resp_body = {
                "status": "ignored",
                "event_id": event_id,
                "order_id": str(order.id),
                "order_status": order.status.value,
            }
    elif is_failure:
        if order.status in (OrderStatus.CREATED, OrderStatus.PAYMENT_PENDING):
            order.payment_status = "FAILED"
            order.status = OrderStatus.FAILED
        resp_body = {
            "status": "processed",
            "event_id": event_id,
            "order_id": str(order.id),
            "order_status": order.status.value,
        }
    else:
        resp_body = {
            "status": "ignored",
            "event_id": event_id,
            "order_id": str(order.id),
            "order_status": order.status.value,
        }

    db.add(
        IdempotencyRecord(
            idempotency_key=event_id,
            method="WEBHOOK",
            path=route_path,
            request_hash=_hash_payload({"event_id": event_id, "order_id": str(order_id)}),
            status_code=200,
            response_body=resp_body,
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        dup = await db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == event_id,
                IdempotencyRecord.method == "WEBHOOK",
                IdempotencyRecord.path == route_path,
            )
        )
        dup_rec = dup.scalar_one_or_none()
        if dup_rec is not None:
            return {**dup_rec.response_body, "idempotent_replay": True}
        return {**resp_body, "idempotent_replay": True}

    if should_publish:
        try:
            await publish_pending_outbox_events(db, redis, batch_size=5)
            await publish_order_event(
                redis,
                order.id,
                "order_status",
                {"status": order.status.value, "payment_status": order.payment_status},
            )
        except Exception:
            pass
    return resp_body


async def get_order_tracking(
    db: AsyncSession, order_id: uuid.UUID, redis: Redis | None = None
) -> OrderTrackingResponse:
    from app.services.rider_service import get_live_rider_location

    res = await db.execute(select(Order).where(Order.id == order_id))
    order = res.scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found")

    rest_res = await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
    restaurant = rest_res.scalar_one()

    rider_lat = None
    rider_lng = None
    rider_stale = False
    if order.assigned_rider_id is not None:
        rider_res = await db.execute(select(Rider).where(Rider.id == order.assigned_rider_id))
        rider = rider_res.scalar_one_or_none()
        if rider is not None:
            if redis is not None:
                rider_lat, rider_lng, rider_stale = await get_live_rider_location(redis, rider)
            else:
                rider_lat, rider_lng = rider.last_lat, rider.last_lng

    eta_info = calculate_dynamic_eta_minutes(
        order_status=order.status.value,
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        delivery_lat=order.delivery_lat,
        delivery_lng=order.delivery_lng,
        prep_time_minutes=restaurant.prep_time_minutes,
        rider_lat=rider_lat,
        rider_lng=rider_lng,
        rider_location_stale=rider_stale,
    )

    from app.config import get_settings
    from app.core.eta import haversine_km

    if (
        get_settings().BATCHING_ENABLED
        and eta_info["eta_available"]
        and order.assigned_rider_id is not None
        and rider is not None
        and rider.route_sequence
        and rider_lat is not None
        and rider_lng is not None
        and not rider_stale
    ):
        seq = rider.route_sequence
        target_idx = next(
            (
                idx
                for idx, st in enumerate(seq)
                if st.get("order_id") == str(order.id) and st.get("type") == "dropoff"
            ),
            None,
        )
        if target_idx is not None:
            cur_lat, cur_lng = rider_lat, rider_lng
            route_dist = 0.0
            for st in seq[: target_idx + 1]:
                route_dist += haversine_km(cur_lat, cur_lng, float(st["lat"]), float(st["lng"]))
                cur_lat, cur_lng = float(st["lat"]), float(st["lng"])
            route_eta = max(1, int((route_dist / 25.0) * 60.0 + 0.99))
            eta_info["distance_km"] = round(route_dist, 3)
            eta_info["eta_minutes"] = max(eta_info["eta_minutes"] or 1, route_eta)
    return OrderTrackingResponse(
        order_id=order.id,
        status=order.status,
        assigned_rider_id=order.assigned_rider_id,
        rider_lat=rider_lat,
        rider_lng=rider_lng,
        eta_minutes=eta_info["eta_minutes"],
        eta_available=eta_info["eta_available"],
        location_status=eta_info["location_status"],
        distance_km=eta_info["distance_km"],
    )
