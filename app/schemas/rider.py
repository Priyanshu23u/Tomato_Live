import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class RiderLocationUpdate(BaseModel):
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    is_online: bool = True


class RiderResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    vehicle_type: str
    capacity: int
    active_orders_count: int
    is_online: bool
    last_lat: float | None = None
    last_lng: float | None = None
    last_seen_at: datetime | None = None

    model_config = {"from_attributes": True}


class NearbyRiderResponse(BaseModel):
    rider_id: uuid.UUID
    distance_km: float
    lat: float
    lng: float
    is_online_heartbeat: bool
    active_orders_count: int
    capacity: int
