import uuid
from datetime import datetime

from pydantic import BaseModel, Field, computed_field

from app.models.order import OrderStatus


class OrderItem(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    quantity: int = Field(ge=1, le=50)
    price_cents: int = Field(ge=0)


class OrderCreateRequest(BaseModel):
    restaurant_id: uuid.UUID
    delivery_lat: float = Field(ge=-90.0, le=90.0)
    delivery_lng: float = Field(ge=-180.0, le=180.0)
    delivery_address: str = Field(default="Customer Address", min_length=1, max_length=255)
    items: list[OrderItem] = Field(default_factory=list)
    total: int | None = Field(default=None, ge=0)
    amount: int | None = Field(default=None, ge=0)
    auto_confirm: bool = False


class OrderStatusUpdateRequest(BaseModel):
    status: OrderStatus


class OrderResponse(BaseModel):
    id: uuid.UUID
    customer_id: uuid.UUID
    restaurant_id: uuid.UUID
    status: OrderStatus
    total_amount_cents: int
    delivery_lat: float
    delivery_lng: float
    delivery_address: str
    items_json: list
    payment_status: str
    is_demo: bool = False
    assigned_rider_id: uuid.UUID | None = None
    dispatch_attempts: int
    created_at: datetime
    confirmed_at: datetime | None = None
    assigned_at: datetime | None = None
    picked_up_at: datetime | None = None
    delivered_at: datetime | None = None
    cancelled_at: datetime | None = None

    model_config = {"from_attributes": True}

    @computed_field
    @property
    def total(self) -> int:
        return self.total_amount_cents


class OrderTrackingResponse(BaseModel):
    order_id: uuid.UUID
    status: OrderStatus
    assigned_rider_id: uuid.UUID | None = None
    rider_lat: float | None = None
    rider_lng: float | None = None
    eta_minutes: int | None = None
    eta_available: bool = True
    location_status: str = "live"
    distance_km: float


class PaymentWebhookPayload(BaseModel):
    event_id: str = Field(min_length=1, max_length=128)
    event_type: str = Field(pattern="^(payment_succeeded|payment_failed)$")
    order_id: uuid.UUID
    amount_cents: int = Field(ge=0)


class EvaluatorPaymentData(BaseModel):
    order_id: uuid.UUID
    amount: int = Field(ge=0)


class EvaluatorPaymentWebhookPayload(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    type: str = Field(pattern=r"^(payment\.succeeded|payment\.failed)$")
    data: EvaluatorPaymentData
