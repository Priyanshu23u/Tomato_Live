import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.models.user import UserRole


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)
    full_name: str = Field(min_length=1, max_length=120)
    role: UserRole = UserRole.CUSTOMER


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: uuid.UUID
    role: UserRole


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class EvalCustomerCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    full_name: str = "Eval Customer"
    password: str = "evalpass123"


class EvalRestaurantCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    full_name: str = "Eval Owner"
    password: str = "evalpass123"
    name: str = "Eval Restaurant"
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    prep_time_minutes: int = Field(default=10, ge=1, le=120)


class EvalRiderCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    full_name: str = "Eval Rider"
    password: str = "evalpass123"
    vehicle_type: str = "bike"
    capacity: int = Field(default=2, ge=1, le=10)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)


class EvalActorResponse(BaseModel):
    user_id: uuid.UUID
    actor_id: uuid.UUID | None = None
    role: UserRole
    access_token: str


class NearPoint(BaseModel):
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)


class EvalActorsBulkRequest(BaseModel):
    riders: int = Field(default=10, ge=0, le=500)
    restaurants: int = Field(default=2, ge=0, le=100)
    customers: int = Field(default=10, ge=0, le=500)
    near: NearPoint = Field(default_factory=lambda: NearPoint(lat=12.9716, lng=77.5946))
    rider_capacity: int = Field(default=2, ge=1, le=10)


class EvalRiderItem(BaseModel):
    id: uuid.UUID
    token: str
    capacity: int


class EvalActorTokenItem(BaseModel):
    id: uuid.UUID
    token: str


class EvalActorsBulkResponse(BaseModel):
    riders: list[EvalRiderItem]
    restaurants: list[EvalActorTokenItem]
    customers: list[EvalActorTokenItem]
