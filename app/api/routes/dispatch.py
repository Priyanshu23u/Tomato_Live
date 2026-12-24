import uuid

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.deps import get_current_user, require_roles
from app.database import get_db
from app.metrics import metrics
from app.models.dispatch import DispatchOffer, OfferStatus, OrderAssignment
from app.models.order import Order, OrderStatus
from app.models.outbox import OutboxEvent
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.redis_client import get_redis
from app.schemas.dispatch import DispatchMetricsResponse, DispatchOfferResponse
from app.services.dispatch_service import accept_dispatch_offer

router = APIRouter(prefix="/dispatch", tags=["dispatch"])


@router.post("/offers/{offer_id}/accept", response_model=DispatchOfferResponse)
async def accept_offer(
    offer_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.RIDER)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> DispatchOfferResponse:
    offer = await accept_dispatch_offer(db, redis, offer_id, current_user)
    return DispatchOfferResponse.model_validate(offer)


@router.get("/metrics", response_model=DispatchMetricsResponse)
async def get_dispatch_metrics(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> DispatchMetricsResponse:
    settings = get_settings()
    stream_len = await redis.xlen(settings.REDIS_STREAM_DISPATCH)
    dlq_len = await redis.xlen(f"{settings.REDIS_STREAM_DISPATCH}:dlq")
    pending = 0
    try:
        info = await redis.xpending(settings.REDIS_STREAM_DISPATCH, settings.REDIS_DISPATCH_GROUP)
        pending = int(info.get("pending", 0)) if isinstance(info, dict) else 0
    except Exception:
        pending = 0

    active_assignments = (
        await db.execute(
            select(func.count(OrderAssignment.id)).where(OrderAssignment.is_active.is_(True))
        )
    ).scalar_one()
    pending_offers = (
        await db.execute(
            select(func.count(DispatchOffer.id)).where(DispatchOffer.status == OfferStatus.PENDING)
        )
    ).scalar_one()
    expired_offers = (
        await db.execute(
            select(func.count(DispatchOffer.id)).where(DispatchOffer.status == OfferStatus.EXPIRED)
        )
    ).scalar_one()
    ready_orders = (
        await db.execute(select(func.count(Order.id)).where(Order.status == OrderStatus.READY))
    ).scalar_one()
    online_riders = (
        await db.execute(select(func.count(Rider.id)).where(Rider.is_online.is_(True)))
    ).scalar_one()
    available_slots = (
        await db.execute(
            select(func.coalesce(func.sum(Rider.capacity - Rider.active_orders_count), 0)).where(
                Rider.is_online.is_(True),
                Rider.active_orders_count < Rider.capacity,
            )
        )
    ).scalar_one()
    outbox_pending = (
        await db.execute(select(func.count(OutboxEvent.id)).where(OutboxEvent.status == "PENDING"))
    ).scalar_one()
    total_orders = (await db.execute(select(func.count(Order.id)))).scalar_one()
    delivered_orders = (
        await db.execute(select(func.count(Order.id)).where(Order.status == OrderStatus.DELIVERED))
    ).scalar_one()
    dispatching_orders = (
        await db.execute(
            select(func.count(Order.id)).where(
                Order.status.in_([OrderStatus.READY, OrderStatus.DISPATCHING])
            )
        )
    ).scalar_one()

    snap = metrics.snapshot()
    return DispatchMetricsResponse(
        stream_length=stream_len,
        pending_messages=pending,
        dlq_length=dlq_len,
        active_assignments=active_assignments,
        pending_offers=pending_offers,
        expired_offers=expired_offers,
        ready_orders=ready_orders,
        online_riders=online_riders,
        available_capacity_slots=int(available_slots),
        outbox_pending=outbox_pending,
        total_orders=total_orders,
        delivered_orders=delivered_orders,
        dispatching_orders=dispatching_orders,
        dispatch_latency_ms=snap.get("timings", {}).get("dispatch_latency_ms", {}),
    )
