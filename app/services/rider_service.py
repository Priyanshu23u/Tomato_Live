import json
import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.exceptions import ForbiddenError, NotFoundError
from app.metrics import metrics
from app.models.dispatch import OrderAssignment
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.schemas.rider import NearbyRiderResponse, RiderLocationUpdate
from app.services.sse_service import publish_order_event


def heartbeat_key(rider_id: uuid.UUID | str) -> str:
    return f"rider:hb:{rider_id}"


def location_cache_key(rider_id: uuid.UUID | str) -> str:
    return f"rider:loc:{rider_id}"


async def update_rider_location(
    db: AsyncSession,
    redis: Redis,
    user: User,
    payload: RiderLocationUpdate,
    target_rider_id: uuid.UUID | None = None,
) -> Rider:
    settings = get_settings()
    res = await db.execute(select(Rider).where(Rider.user_id == user.id))
    rider = res.scalar_one_or_none()
    if rider is None and user.role == UserRole.ADMIN and target_rider_id is not None:
        res = await db.execute(select(Rider).where(Rider.id == target_rider_id))
        rider = res.scalar_one_or_none()
    if rider is None:
        raise NotFoundError("Rider profile not found")
    if target_rider_id is not None and rider.id != target_rider_id and user.role != UserRole.ADMIN:
        raise ForbiddenError("Cannot update location for another rider")

    now = datetime.now(UTC)
    now_ts = now.timestamp()

    # Guard against concurrent out-of-order pings regressing freshness
    loc_key = location_cache_key(rider.id)
    cached_raw = await redis.get(loc_key)
    if cached_raw:
        try:
            cached = json.loads(cached_raw)
            if float(cached.get("ts", 0.0)) > now_ts:
                now_ts = float(cached["ts"])
                now = datetime.fromtimestamp(now_ts, tz=UTC)
        except Exception:
            pass

    pipe = redis.pipeline()
    if payload.is_online:
        pipe.geoadd(settings.REDIS_GEO_KEY, (payload.lng, payload.lat, str(rider.id)))
        pipe.setex(heartbeat_key(rider.id), settings.RIDER_HEARTBEAT_TTL_SECONDS, str(now_ts))
        pipe.setex(
            loc_key,
            settings.RIDER_HEARTBEAT_TTL_SECONDS * 2,
            json.dumps({"lat": payload.lat, "lng": payload.lng, "ts": now_ts}),
        )
    else:
        pipe.zrem(settings.REDIS_GEO_KEY, str(rider.id))
        pipe.delete(heartbeat_key(rider.id))
        pipe.delete(loc_key)
    await pipe.execute()

    # Avoid unnecessary PostgreSQL writes on every ping: sync DB on online state change,
    # first ping, or every 15 seconds.
    needs_db_sync = (
        rider.is_online != payload.is_online
        or rider.last_seen_at is None
        or (now - rider.last_seen_at).total_seconds() >= 15.0
    )
    if needs_db_sync:
        if rider.last_seen_at is None or now >= rider.last_seen_at:
            rider.last_lat = payload.lat
            rider.last_lng = payload.lng
            rider.last_seen_at = now
        rider.is_online = payload.is_online
        await db.commit()
        await db.refresh(rider)
    else:
        # Reflect latest in-memory values in response without committing a DB write
        rider.last_lat = payload.lat
        rider.last_lng = payload.lng
        rider.last_seen_at = now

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
                "ts": now.isoformat(),
            },
        )

    return rider


async def get_live_rider_location(
    redis: Redis, rider: Rider
) -> tuple[float | None, float | None, bool]:
    """Return (lat, lng, is_stale) preferring fresh Redis location cache."""
    settings = get_settings()
    cached_raw = await redis.get(location_cache_key(rider.id))
    hb = await redis.get(heartbeat_key(rider.id))
    if cached_raw and hb is not None:
        try:
            data = json.loads(cached_raw)
            age = datetime.now(UTC).timestamp() - float(data["ts"])
            is_stale = age > settings.RIDER_HEARTBEAT_TTL_SECONDS
            return (float(data["lat"]), float(data["lng"]), is_stale)
        except Exception:
            pass

    if rider.last_lat is not None and rider.last_lng is not None and rider.last_seen_at is not None:
        age = (datetime.now(UTC) - rider.last_seen_at).total_seconds()
        return (rider.last_lat, rider.last_lng, age > settings.RIDER_HEARTBEAT_TTL_SECONDS)

    return (None, None, True)


async def cleanup_stale_geo_riders(redis: Redis) -> int:
    """Remove GEO members whose heartbeat key has expired."""
    settings = get_settings()
    members = await redis.zrange(settings.REDIS_GEO_KEY, 0, -1)
    if not members:
        return 0
    hb_vals = await redis.mget([heartbeat_key(m) for m in members])
    stale = [m for m, hb in zip(members, hb_vals, strict=False) if hb is None]
    if stale:
        await redis.zrem(settings.REDIS_GEO_KEY, *stale)
    return len(stale)


async def find_nearby_riders(
    db: AsyncSession,
    redis: Redis,
    lat: float,
    lng: float,
    radius_km: float | None = None,
    count: int = 100,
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
    now_ts = datetime.now(UTC).timestamp()

    online_entries = []
    online_uuids = []
    for item, hb in zip(raw, hb_values, strict=False):
        if hb is None:
            continue
        try:
            if now_ts - float(hb) > settings.RIDER_HEARTBEAT_TTL_SECONDS:
                continue
        except ValueError:
            pass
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
