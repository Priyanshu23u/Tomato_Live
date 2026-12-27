import uuid

from fastapi import APIRouter, Depends, Query
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.deps import get_current_user, require_roles
from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.rate_limit import check_rate_limit
from app.core.security import (
    compute_timestamped_webhook_signature,
    verify_timestamped_webhook_signature,
)
from app.database import get_db
from app.models.order import Order, OrderStatus
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.redis_client import get_redis
from app.schemas.order import OrderResponse
from app.services.dispatch_service import get_pending_offers_for_rider
from app.services.order_service import get_order_for_user, process_payment_webhook
from app.services.surge_service import compute_surge_snapshot

router = APIRouter(prefix="/api", tags=["frontend-helpers"])


@router.get("/restaurants")
async def list_restaurants(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    res = await db.execute(
        select(Restaurant)
        .where(Restaurant.is_open.is_(True))
        .order_by(Restaurant.created_at.desc())
        .limit(100)
    )
    items = [
        {
            "id": str(r.id),
            "name": r.name,
            "lat": r.lat,
            "lng": r.lng,
            "prep_time_minutes": r.prep_time_minutes,
            "is_open": r.is_open,
        }
        for r in res.scalars().all()
    ]
    return {"restaurants": items}


@router.get("/orders")
async def list_customer_orders(
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_roles(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    q = select(Order)
    if current_user.role == UserRole.CUSTOMER:
        q = q.where(Order.customer_id == current_user.id)
    q = q.order_by(Order.created_at.desc()).offset(offset).limit(limit)
    res = await db.execute(q)
    orders = [OrderResponse.model_validate(o).model_dump(mode="json") for o in res.scalars().all()]
    return {"orders": orders, "limit": limit, "offset": offset}


@router.get("/restaurant/orders")
async def list_restaurant_orders(
    status: OrderStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(require_roles(UserRole.RESTAURANT, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    q = select(Order)
    if current_user.role == UserRole.RESTAURANT:
        rest_res = await db.execute(
            select(Restaurant.id).where(Restaurant.owner_id == current_user.id)
        )
        rest_ids = [r[0] for r in rest_res.all()]
        if not rest_ids:
            return {"orders": []}
        q = q.where(Order.restaurant_id.in_(rest_ids))
    if status is not None:
        q = q.where(Order.status == status)
    q = q.order_by(Order.created_at.desc()).limit(limit)
    res = await db.execute(q)
    orders = [OrderResponse.model_validate(o).model_dump(mode="json") for o in res.scalars().all()]
    return {"orders": orders}


@router.get("/rider/orders")
async def list_rider_active_orders(
    current_user: User = Depends(require_roles(UserRole.RIDER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    rider_res = await db.execute(select(Rider).where(Rider.user_id == current_user.id))
    rider = rider_res.scalar_one_or_none()
    if rider is None:
        raise NotFoundError("Rider profile not found")

    res = await db.execute(
        select(Order)
        .where(
            Order.assigned_rider_id == rider.id,
            Order.status.in_(
                [
                    OrderStatus.READY,
                    OrderStatus.ACCEPTED,
                    OrderStatus.ASSIGNED,
                    OrderStatus.PICKED_UP,
                ]
            ),
        )
        .order_by(Order.assigned_at.asc())
    )
    orders = [OrderResponse.model_validate(o).model_dump(mode="json") for o in res.scalars().all()]
    return {
        "rider": {
            "id": str(rider.id),
            "name": rider.name,
            "is_online": rider.is_online,
            "capacity": rider.capacity,
            "active_orders_count": rider.active_orders_count,
            "last_lat": rider.last_lat,
            "last_lng": rider.last_lng,
            "route_sequence": rider.route_sequence or [],
        },
        "orders": orders,
    }


@router.get("/rider/offers")
async def list_rider_offer_details(
    current_user: User = Depends(require_roles(UserRole.RIDER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Frontend-specific offer endpoint with expiration timestamps for countdown UI."""
    offers = await get_pending_offers_for_rider(db, current_user)
    return {
        "offers": [
            {
                "offer_id": str(o.id),
                "order_id": str(o.order_id),
                "expires_at": o.expires_at.isoformat(),
            }
            for o in offers
        ]
    }


@router.get("/admin/overview")
async def admin_overview(
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    riders_res = await db.execute(select(Rider).order_by(Rider.updated_at.desc()).limit(150))
    riders = [
        {
            "id": str(r.id),
            "name": r.name,
            "is_online": r.is_online,
            "active_orders_count": r.active_orders_count,
            "capacity": r.capacity,
            "last_lat": r.last_lat,
            "last_lng": r.last_lng,
            "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else None,
        }
        for r in riders_res.scalars().all()
    ]

    orders_res = await db.execute(select(Order).order_by(Order.created_at.desc()).limit(50))
    recent_orders = [
        {
            "id": str(o.id),
            "status": o.status.value,
            "payment_status": o.payment_status,
            "total": o.total_amount_cents,
            "assigned_rider_id": str(o.assigned_rider_id) if o.assigned_rider_id else None,
            "dispatch_attempts": o.dispatch_attempts,
            "created_at": o.created_at.isoformat() if o.created_at else None,
        }
        for o in orders_res.scalars().all()
    ]

    surge = await compute_surge_snapshot(db)
    return {"riders": riders, "recent_orders": recent_orders, "surge": surge}


@router.post("/demo/orders/{order_id}/pay")
async def demo_mock_pay_order(
    order_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> dict:
    """
    Synthetic demonstration payment endpoint (only enabled when DEMO_MODE_ENABLED=true).
    Never exposes PAYMENT_WEBHOOK_SECRET to browser JavaScript.
    """
    settings = get_settings()
    if not settings.DEMO_MODE_ENABLED:
        raise ForbiddenError("Demo payment endpoint is disabled")

    await check_rate_limit(
        redis,
        scope="demo_pay",
        identifier=str(current_user.id),
        limit_per_minute=settings.RATE_LIMIT_ORDERS_PER_MIN,
    )

    order = await get_order_for_user(db, order_id, current_user)
    if not order.is_demo:
        raise ForbiddenError("Only synthetic demonstration orders are eligible for demo payment")
    event_id = f"demo_pay_{order.id}"
    payload = (
        f'{{"id":"{event_id}","type":"payment.succeeded",'
        f'"data":{{"order_id":"{order.id}","amount":{order.total_amount_cents}}}}}'
    ).encode()
    sig_header = compute_timestamped_webhook_signature(
        payload, secret=settings.PAYMENT_WEBHOOK_SECRET
    )
    ok, reason = verify_timestamped_webhook_signature(
        payload,
        sig_header,
        secret=settings.PAYMENT_WEBHOOK_SECRET,
        tolerance_seconds=settings.WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS,
    )
    if not ok:
        raise ForbiddenError(f"Payment signature verification failed: {reason}")
    return await process_payment_webhook(
        db=db,
        redis=redis,
        event_id=event_id,
        event_type="payment.succeeded",
        order_id=order.id,
        expected_amount=order.total_amount_cents,
        route_path="/api/demo/orders/pay",
    )
