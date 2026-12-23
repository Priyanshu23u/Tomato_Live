from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, UnauthorizedError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.schemas.auth import (
    EvalActorResponse,
    EvalCustomerCreate,
    EvalRestaurantCreate,
    EvalRiderCreate,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
)


async def register_user(db: AsyncSession, payload: RegisterRequest) -> User:
    existing = await db.execute(select(User).where(User.email == payload.email))
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("Email already registered")

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        role=payload.role,
    )
    db.add(user)
    await db.flush()

    if payload.role == UserRole.RIDER:
        rider = Rider(user_id=user.id, name=payload.full_name)
        db.add(rider)

    await db.commit()
    await db.refresh(user)
    return user


async def authenticate_user(db: AsyncSession, payload: LoginRequest) -> TokenResponse:
    result = await db.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise UnauthorizedError("Invalid email or password")
    if not user.is_active:
        raise UnauthorizedError("Account is disabled")

    token = create_access_token(subject=str(user.id), role=user.role.value)
    return TokenResponse(access_token=token, user_id=user.id, role=user.role)


async def create_eval_customer(db: AsyncSession, payload: EvalCustomerCreate) -> EvalActorResponse:
    existing = await db.execute(select(User).where(User.email == payload.email))
    user = existing.scalar_one_or_none()
    if user is None:
        user = User(
            email=payload.email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
            role=UserRole.CUSTOMER,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    token = create_access_token(subject=str(user.id), role=user.role.value)
    return EvalActorResponse(user_id=user.id, actor_id=user.id, role=user.role, access_token=token)


async def create_eval_restaurant(
    db: AsyncSession, payload: EvalRestaurantCreate
) -> EvalActorResponse:
    existing = await db.execute(select(User).where(User.email == payload.email))
    user = existing.scalar_one_or_none()
    if user is None:
        user = User(
            email=payload.email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
            role=UserRole.RESTAURANT,
        )
        db.add(user)
        await db.flush()
        restaurant = Restaurant(
            owner_id=user.id,
            name=payload.name,
            lat=payload.lat,
            lng=payload.lng,
            prep_time_minutes=payload.prep_time_minutes,
        )
        db.add(restaurant)
        await db.commit()
        await db.refresh(user)
        await db.refresh(restaurant)
    else:
        rest_res = await db.execute(select(Restaurant).where(Restaurant.owner_id == user.id))
        restaurant = rest_res.scalar_one_or_none()
        if restaurant is None:
            restaurant = Restaurant(
                owner_id=user.id,
                name=payload.name,
                lat=payload.lat,
                lng=payload.lng,
                prep_time_minutes=payload.prep_time_minutes,
            )
            db.add(restaurant)
            await db.commit()
            await db.refresh(restaurant)

    token = create_access_token(subject=str(user.id), role=user.role.value)
    return EvalActorResponse(
        user_id=user.id, actor_id=restaurant.id, role=user.role, access_token=token
    )


async def create_eval_rider(db: AsyncSession, payload: EvalRiderCreate) -> EvalActorResponse:
    existing = await db.execute(select(User).where(User.email == payload.email))
    user = existing.scalar_one_or_none()
    if user is None:
        user = User(
            email=payload.email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
            role=UserRole.RIDER,
        )
        db.add(user)
        await db.flush()
        rider = Rider(
            user_id=user.id,
            name=payload.full_name,
            vehicle_type=payload.vehicle_type,
            capacity=payload.capacity,
            last_lat=payload.lat,
            last_lng=payload.lng,
        )
        db.add(rider)
        await db.commit()
        await db.refresh(user)
        await db.refresh(rider)
    else:
        rider_res = await db.execute(select(Rider).where(Rider.user_id == user.id))
        rider = rider_res.scalar_one_or_none()
        if rider is None:
            rider = Rider(
                user_id=user.id,
                name=payload.full_name,
                vehicle_type=payload.vehicle_type,
                capacity=payload.capacity,
                last_lat=payload.lat,
                last_lng=payload.lng,
            )
            db.add(rider)
            await db.commit()
            await db.refresh(rider)

    token = create_access_token(subject=str(user.id), role=user.role.value)
    return EvalActorResponse(user_id=user.id, actor_id=rider.id, role=user.role, access_token=token)
