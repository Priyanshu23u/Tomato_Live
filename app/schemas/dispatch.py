import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.dispatch import OfferStatus


class DispatchOfferResponse(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    rider_id: uuid.UUID
    status: OfferStatus
    expires_at: datetime
    created_at: datetime
    responded_at: datetime | None = None

    model_config = {"from_attributes": True}


class RiderOfferItem(BaseModel):
    offer_id: uuid.UUID
    order_id: uuid.UUID
    expires_at: datetime | None = None


class RiderOffersListResponse(BaseModel):
    offers: list[RiderOfferItem]


class DispatchMetricsResponse(BaseModel):
    stream_length: int
    pending_messages: int
    dlq_length: int
    active_assignments: int
    pending_offers: int = 0
    expired_offers: int = 0
    ready_orders: int = 0
    online_riders: int = 0
    available_capacity_slots: int = 0
    outbox_pending: int = 0
    total_orders: int
    delivered_orders: int
    dispatching_orders: int
    dispatch_latency_ms: dict = {}
