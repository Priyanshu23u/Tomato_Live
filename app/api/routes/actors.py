from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.auth import (
    EvalActorResponse,
    EvalCustomerCreate,
    EvalRestaurantCreate,
    EvalRiderCreate,
)
from app.services.auth_service import (
    create_eval_customer,
    create_eval_restaurant,
    create_eval_rider,
)

router = APIRouter(prefix="/actors", tags=["actors"])


@router.post("/customers", response_model=EvalActorResponse, status_code=status.HTTP_201_CREATED)
async def create_customer_actor(
    payload: EvalCustomerCreate,
    db: AsyncSession = Depends(get_db),
) -> EvalActorResponse:
    return await create_eval_customer(db, payload)


@router.post("/restaurants", response_model=EvalActorResponse, status_code=status.HTTP_201_CREATED)
async def create_restaurant_actor(
    payload: EvalRestaurantCreate,
    db: AsyncSession = Depends(get_db),
) -> EvalActorResponse:
    return await create_eval_restaurant(db, payload)


@router.post("/riders", response_model=EvalActorResponse, status_code=status.HTTP_201_CREATED)
async def create_rider_actor(
    payload: EvalRiderCreate,
    db: AsyncSession = Depends(get_db),
) -> EvalActorResponse:
    return await create_eval_rider(db, payload)
