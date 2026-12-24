import uuid

from fastapi import APIRouter, Depends, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_idempotency_key, require_roles
from app.database import get_db
from app.models.order import OrderStatus
from app.models.user import User, UserRole
from app.redis_client import get_redis
from app.schemas.order import OrderCreateRequest, OrderResponse, OrderTrackingResponse
from app.services.order_service import (
    create_order,
    get_order_for_user,
    get_order_tracking,
    transition_order_status,
)

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_new_order(
    payload: OrderCreateRequest,
    idempotency_key: str | None = Depends(get_idempotency_key),
    current_user: User = Depends(require_roles(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> OrderResponse:
    return await create_order(db, redis, current_user, payload, idempotency_key=idempotency_key)


@router.get("/{order_id}", response_model=OrderResponse)
async def get_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrderResponse:
    order = await get_order_for_user(db, order_id, current_user)
    return OrderResponse.model_validate(order)


@router.get("/{order_id}/tracking", response_model=OrderTrackingResponse)
async def track_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> OrderTrackingResponse:
    await get_order_for_user(db, order_id, current_user)
    return await get_order_tracking(db, order_id, redis=redis)


@router.post("/{order_id}/pickup", response_model=OrderResponse)
async def pickup_order(
    order_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.RIDER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> OrderResponse:
    order = await transition_order_status(
        db, redis, order_id, OrderStatus.PICKED_UP, actor=current_user
    )
    return OrderResponse.model_validate(order)


@router.post("/{order_id}/deliver", response_model=OrderResponse)
async def deliver_order(
    order_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.RIDER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> OrderResponse:
    order = await transition_order_status(
        db, redis, order_id, OrderStatus.DELIVERED, actor=current_user
    )
    return OrderResponse.model_validate(order)


@router.post("/{order_id}/cancel", response_model=OrderResponse)
async def cancel_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> OrderResponse:
    order = await transition_order_status(
        db, redis, order_id, OrderStatus.CANCELLED, actor=current_user
    )
    return OrderResponse.model_validate(order)
