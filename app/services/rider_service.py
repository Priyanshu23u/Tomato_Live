import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.exceptions import NotFoundError
from app.metrics import metrics
from app.models.dispatch import OrderAssignment
from app.models.rider import Rider
from app.models.user import User
from app.schemas.rider import NearbyRiderResponse, RiderLocationUpdate
from app.services.sse_service import publish_order_event


def heartbeat_key(rider_id: uuid.UUID | str) -> str:
    return f"rider:hb:{rider_id}"


async def update_rider_location(
    db: AsyncSession,
    redis: Redis,
    user: User,
    payload: RiderLocationUpdate,
) -> Rider:
    settings = get_settings()
    res = await db.execute(select(Rider).where(Rider.user_id == user.id))
    rider = res.scalar_one_or_none()
    if rider is None:
        raise NotFoundError("Rider profile not found")

    now = datetime.now(UTC)
    rider.last_lat = payload.lat
    rider.last_lng = payload.lng
    rider.last_seen_at = now
    rider.is_online = payload.is_online
    await db.commit()
    await db.refresh(rider)

    pipe = redis.pipeline()
    if payload.is_online:
        pipe.geoadd(settings.REDIS_GEO_KEY, (payload.lng, payload.lat, str(rider.id)))
        pipe.setex(heartbeat_key(rider.id), settings.RIDER_HEARTBEAT_TTL_SECONDS, "1")
    else:
        pipe.zrem(settings.REDIS_GEO_KEY, str(rider.id))
        pipe.delete(heartbeat_key(rider.id))
    await pipe.execute()

    metrics.inc("rider_location_updates")

    # Notify active order SSE streams
    active_res = await db.execute(
        select(OrderAssignment.order_id).where(
            OrderAssignment.rider_id == rider.id,
            OrderAssignment.is_active.is_(True),
        )
    )
    for (order_id,) in active_res.all():
        await publish_order_event(
            redis,
            order_id,
            "rider_location",
            {
                "rider_id": str(rider.id),
                "lat": payload.lat,
                "lng": payload.lng,
            },
        )

    return rider


async def find_nearby_riders(
    db: AsyncSession,
    redis: Redis,
    lat: float,
    lng: float,
    radius_km: float | None = None,
    count: int = 25,
) -> list[NearbyRiderResponse]:
    settings = get_settings()
    rad = radius_km or settings.DISPATCH_SEARCH_RADIUS_KM

    raw = await redis.geosearch(
        settings.REDIS_GEO_KEY,
        longitude=lng,
        latitude=lat,
        radius=rad,
        unit="km",
        withdist=True,
        withcoord=True,
        sort="ASC",
        count=count,
    )
    if not raw:
        return []

    rider_ids = [item[0] for item in raw]
    hb_values = await redis.mget([heartbeat_key(rid) for rid in rider_ids])

    online_entries = []
    online_uuids = []
    for item, hb in zip(raw, hb_values, strict=False):
        if hb is None:
            continue
        rid_str, dist_km, coords = item[0], float(item[1]), item[2]
        rid_uuid = uuid.UUID(rid_str)
        online_entries.append((rid_uuid, dist_km, float(coords[1]), float(coords[0])))
        online_uuids.append(rid_uuid)

    if not online_uuids:
        return []

    res = await db.execute(
        select(Rider).where(
            Rider.id.in_(online_uuids),
            Rider.is_online.is_(True),
            Rider.active_orders_count < Rider.capacity,
        )
    )
    eligible_map = {r.id: r for r in res.scalars().all()}

    results: list[NearbyRiderResponse] = []
    for rid_uuid, dist_km, r_lat, r_lng in online_entries:
        rider = eligible_map.get(rid_uuid)
        if rider is None:
            continue
        results.append(
            NearbyRiderResponse(
                rider_id=rid_uuid,
                distance_km=round(dist_km, 3),
                lat=r_lat,
                lng=r_lng,
                is_online_heartbeat=True,
                active_orders_count=rider.active_orders_count,
                capacity=rider.capacity,
            )
        )
    return results
