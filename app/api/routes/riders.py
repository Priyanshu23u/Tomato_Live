from fastapi import APIRouter, Depends, Query
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_roles
from app.core.exceptions import NotFoundError
from app.database import get_db
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.redis_client import get_redis
from app.schemas.rider import NearbyRiderResponse, RiderLocationUpdate, RiderResponse
from app.services.rider_service import find_nearby_riders, update_rider_location

router = APIRouter(prefix="/riders", tags=["riders"])


@router.post("/location", response_model=RiderResponse)
async def post_rider_location(
    payload: RiderLocationUpdate,
    current_user: User = Depends(require_roles(UserRole.RIDER)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> RiderResponse:
    rider = await update_rider_location(db, redis, current_user, payload)
    return RiderResponse.model_validate(rider)


@router.get("/me", response_model=RiderResponse)
async def get_my_rider_profile(
    current_user: User = Depends(require_roles(UserRole.RIDER)),
    db: AsyncSession = Depends(get_db),
) -> RiderResponse:
    res = await db.execute(select(Rider).where(Rider.user_id == current_user.id))
    rider = res.scalar_one_or_none()
    if rider is None:
        raise NotFoundError("Rider profile not found")
    return RiderResponse.model_validate(rider)


@router.get("/nearby", response_model=list[NearbyRiderResponse])
async def get_nearby_riders(
    lat: float = Query(ge=-90.0, le=90.0),
    lng: float = Query(ge=-180.0, le=180.0),
    radius_km: float = Query(default=5.0, gt=0.0, le=50.0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> list[NearbyRiderResponse]:
    return await find_nearby_riders(db, redis, lat=lat, lng=lng, radius_km=radius_km)
