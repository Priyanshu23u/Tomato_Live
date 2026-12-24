from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.order import Order, OrderStatus
from app.models.rider import Rider


async def compute_surge_snapshot(db: AsyncSession) -> dict:
    """
    Compute demand-to-capacity metrics for surge-aware dispatch:
    - ready_orders: orders waiting in READY/DISPATCHING
    - online_riders: riders currently online
    - available_slots: sum(capacity - active_orders_count) for online riders
    - oldest_waiting_seconds: age of the oldest waiting order
    - demand_capacity_ratio: ready_orders / max(available_slots, 1)
    - surge_active: whether ratio >= SURGE_DEMAND_THRESHOLD
    """
    settings = get_settings()

    ready_orders = (
        await db.execute(
            select(func.count(Order.id)).where(
                Order.status.in_([OrderStatus.READY, OrderStatus.DISPATCHING])
            )
        )
    ).scalar_one()

    oldest_dt = (
        await db.execute(
            select(func.min(Order.confirmed_at)).where(
                Order.status.in_([OrderStatus.READY, OrderStatus.DISPATCHING])
            )
        )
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

    oldest_waiting_sec = 0.0
    if oldest_dt is not None:
        oldest_waiting_sec = max(0.0, (datetime.now(UTC) - oldest_dt).total_seconds())

    ratio = ready_orders / max(int(available_slots), 1)
    surge_active = settings.SURGE_ENABLED and (
        ratio >= settings.SURGE_DEMAND_THRESHOLD or oldest_waiting_sec > 20.0
    )
    effective_radius = (
        settings.SURGE_MAX_RADIUS_KM if surge_active else settings.DISPATCH_SEARCH_RADIUS_KM
    )

    return {
        "surge_enabled": settings.SURGE_ENABLED,
        "surge_active": surge_active,
        "ready_orders": int(ready_orders),
        "online_riders": int(online_riders),
        "available_slots": int(available_slots),
        "oldest_waiting_seconds": round(oldest_waiting_sec, 2),
        "demand_capacity_ratio": round(ratio, 3),
        "effective_search_radius_km": effective_radius,
    }
