import hashlib
import json
import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.eta import calculate_dynamic_eta_minutes
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    InvalidTransitionError,
    NotFoundError,
)
from app.metrics import metrics
from app.models.dispatch import OrderAssignment
from app.models.idempotency import IdempotencyRecord
from app.models.order import VALID_ORDER_TRANSITIONS, Order, OrderStatus
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.schemas.order import OrderCreateRequest, OrderResponse, OrderTrackingResponse
from app.services.sse_service import publish_order_event


def _hash_payload(data: dict) -> str:
    canonical = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def enqueue_order_dispatch(redis: Redis, order_id: uuid.UUID) -> str:
    settings = get_settings()
    msg_id = await redis.xadd(
        settings.REDIS_STREAM_DISPATCH,
        {"order_id": str(order_id)},
    )
    metrics.inc("dispatch_enqueued")
    return msg_id


async def create_order(
    db: AsyncSession,
    redis: Redis,
    customer: User,
    payload: OrderCreateRequest,
    idempotency_key: str | None = None,
) -> OrderResponse:
    req_hash = _hash_payload(payload.model_dump())
    path = "/api/v1/orders"
    method = "POST"

    if idempotency_key:
        existing = await db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == idempotency_key,
                IdempotencyRecord.method == method,
                IdempotencyRecord.path == path,
            )
        )
        rec = existing.scalar_one_or_none()
        if rec is not None:
            if rec.request_hash != req_hash:
                raise ConflictError("Idempotency-Key reused with different payload")
            return OrderResponse.model_validate(rec.response_body)

    rest_res = await db.execute(select(Restaurant).where(Restaurant.id == payload.restaurant_id))
    restaurant = rest_res.scalar_one_or_none()
    if restaurant is None:
        raise NotFoundError("Restaurant not found")
    if not restaurant.is_open:
        raise ConflictError("Restaurant is currently closed")

    total_cents = sum(item.quantity * item.price_cents for item in payload.items)
    now = datetime.now(UTC)

    initial_status = (
        OrderStatus.DISPATCHING if payload.auto_confirm else OrderStatus.PAYMENT_PENDING
    )
    payment_status = "SUCCEEDED" if payload.auto_confirm else "PENDING"

    order = Order(
        customer_id=customer.id,
        restaurant_id=restaurant.id,
        status=initial_status,
        total_amount_cents=total_cents,
        delivery_lat=payload.delivery_lat,
        delivery_lng=payload.delivery_lng,
        delivery_address=payload.delivery_address,
        items_json=[item.model_dump() for item in payload.items],
        payment_status=payment_status,
        confirmed_at=now if payload.auto_confirm else None,
    )
    db.add(order)
    await db.flush()

    response_obj = OrderResponse.model_validate(order)

    if idempotency_key:
        record = IdempotencyRecord(
            idempotency_key=idempotency_key,
            method=method,
            path=path,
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
                    IdempotencyRecord.idempotency_key == idempotency_key,
                    IdempotencyRecord.method == method,
                    IdempotencyRecord.path == path,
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

    if order.status == OrderStatus.DISPATCHING:
        await enqueue_order_dispatch(redis, order.id)
        await publish_order_event(
            redis,
            order.id,
            "order_status",
            {"status": order.status.value, "payment_status": order.payment_status},
        )

    return OrderResponse.model_validate(order)


async def get_order_for_user(db: AsyncSession, order_id: uuid.UUID, user: User) -> Order:
    result = await db.execute(select(Order).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found")
    if user.role == UserRole.CUSTOMER and order.customer_id != user.id:
        raise ForbiddenError("Cannot access another customer's order")
    return order


async def _release_active_assignment(db: AsyncSession, order_id: uuid.UUID, reason: str) -> None:
    assign_res = await db.execute(
        select(OrderAssignment)
        .where(OrderAssignment.order_id == order_id, OrderAssignment.is_active.is_(True))
        .with_for_update()
    )
    assignment = assign_res.scalar_one_or_none()
    if assignment is None:
        return

    assignment.is_active = False
    assignment.completed_at = datetime.now(UTC)
    assignment.released_reason = reason

    rider_res = await db.execute(
        select(Rider).where(Rider.id == assignment.rider_id).with_for_update()
    )
    rider = rider_res.scalar_one_or_none()
    if rider is not None and rider.active_orders_count > 0:
        rider.active_orders_count -= 1


async def transition_order_status(
    db: AsyncSession,
    redis: Redis,
    order_id: uuid.UUID,
    target_status: OrderStatus,
    actor: User | None = None,
) -> Order:
    result = await db.execute(select(Order).where(Order.id == order_id).with_for_update())
    order = result.scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found")

    if target_status == order.status:
        return order

    allowed = VALID_ORDER_TRANSITIONS.get(order.status, set())
    if target_status not in allowed:
        raise InvalidTransitionError(
            f"Cannot transition order from {order.status.value} to {target_status.value}"
        )

    if actor is not None and actor.role == UserRole.CUSTOMER:
        if order.customer_id != actor.id:
            raise ForbiddenError("Not your order")
        if target_status != OrderStatus.CANCELLED:
            raise ForbiddenError("Customers can only cancel orders")

    now = datetime.now(UTC)
    order.status = target_status

    if target_status == OrderStatus.CONFIRMED:
        order.confirmed_at = now
        order.payment_status = "SUCCEEDED"
    elif target_status == OrderStatus.PICKED_UP:
        order.picked_up_at = now
    elif target_status == OrderStatus.DELIVERED:
        order.delivered_at = now
        await _release_active_assignment(db, order.id, reason="delivered")
        metrics.inc("orders_delivered")
    elif target_status == OrderStatus.CANCELLED:
        order.cancelled_at = now
        await _release_active_assignment(db, order.id, reason="cancelled")
        metrics.inc("orders_cancelled")

    await db.commit()
    await db.refresh(order)

    await publish_order_event(
        redis,
        order.id,
        "order_status",
        {
            "status": order.status.value,
            "assigned_rider_id": str(order.assigned_rider_id) if order.assigned_rider_id else None,
        },
    )
    return order


async def process_payment_webhook(
    db: AsyncSession,
    redis: Redis,
    event_id: str,
    event_type: str,
    order_id: uuid.UUID,
) -> dict:
    # Idempotent by event_id
    existing = await db.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.idempotency_key == event_id,
            IdempotencyRecord.method == "WEBHOOK",
            IdempotencyRecord.path == "/api/v1/webhooks/payment",
        )
    )
    rec = existing.scalar_one_or_none()
    if rec is not None:
        return rec.response_body

    res = await db.execute(select(Order).where(Order.id == order_id).with_for_update())
    order = res.scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found")

    now = datetime.now(UTC)
    should_enqueue = False

    if event_type == "payment_succeeded":
        if order.status in (OrderStatus.CREATED, OrderStatus.PAYMENT_PENDING):
            order.payment_status = "SUCCEEDED"
            order.confirmed_at = now
            order.status = OrderStatus.DISPATCHING
            should_enqueue = True
    elif event_type == "payment_failed":
        if order.status in (OrderStatus.CREATED, OrderStatus.PAYMENT_PENDING):
            order.payment_status = "FAILED"
            order.status = OrderStatus.FAILED

    resp_body = {
        "status": "processed",
        "event_id": event_id,
        "order_id": str(order.id),
        "order_status": order.status.value,
    }
    db.add(
        IdempotencyRecord(
            idempotency_key=event_id,
            method="WEBHOOK",
            path="/api/v1/webhooks/payment",
            request_hash=_hash_payload({"event_id": event_id, "order_id": str(order_id)}),
            status_code=200,
            response_body=resp_body,
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return resp_body

    if should_enqueue:
        await enqueue_order_dispatch(redis, order.id)
        await publish_order_event(
            redis,
            order.id,
            "order_status",
            {"status": order.status.value, "payment_status": order.payment_status},
        )
    return resp_body


async def get_order_tracking(db: AsyncSession, order_id: uuid.UUID) -> OrderTrackingResponse:
    res = await db.execute(select(Order).where(Order.id == order_id))
    order = res.scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found")

    rest_res = await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
    restaurant = rest_res.scalar_one()

    rider_lat = None
    rider_lng = None
    if order.assigned_rider_id is not None:
        rider_res = await db.execute(select(Rider).where(Rider.id == order.assigned_rider_id))
        rider = rider_res.scalar_one_or_none()
        if rider is not None:
            rider_lat = rider.last_lat
            rider_lng = rider.last_lng

    eta_info = calculate_dynamic_eta_minutes(
        order_status=order.status.value,
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        delivery_lat=order.delivery_lat,
        delivery_lng=order.delivery_lng,
        prep_time_minutes=restaurant.prep_time_minutes,
        rider_lat=rider_lat,
        rider_lng=rider_lng,
    )
    return OrderTrackingResponse(
        order_id=order.id,
        status=order.status,
        assigned_rider_id=order.assigned_rider_id,
        rider_lat=rider_lat,
        rider_lng=rider_lng,
        eta_minutes=eta_info["eta_minutes"],
        distance_km=eta_info["distance_km"],
    )
