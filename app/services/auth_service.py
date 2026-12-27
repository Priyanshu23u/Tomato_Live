import random
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, UnauthorizedError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User, UserRole
from app.schemas.auth import (
    EvalActorResponse,
    EvalActorsBulkRequest,
    EvalActorsBulkResponse,
    EvalActorTokenItem,
    EvalCustomerCreate,
    EvalRestaurantCreate,
    EvalRiderCreate,
    EvalRiderItem,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
)


async def register_user(db: AsyncSession, payload: RegisterRequest) -> User:
    if payload.role == UserRole.ADMIN:
        raise ForbiddenError("Public registration cannot create admin accounts")
    if payload.email.lower().endswith("@eval.tomato.local"):
        raise ForbiddenError("Reserved synthetic evaluation domain")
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


async def create_eval_actors_bulk(
    db: AsyncSession,
    payload: EvalActorsBulkRequest,
) -> EvalActorsBulkResponse:
    """Provision riders, restaurants, and customers in bulk for evaluation."""
    tag = uuid.uuid4().hex[:8]
    pw_hash = hash_password("evalpass123")

    riders_out: list[EvalRiderItem] = []
    restaurants_out: list[EvalActorTokenItem] = []
    customers_out: list[EvalActorTokenItem] = []

    for i in range(payload.riders):
        user = User(
            email=f"eval_rider_{tag}_{i}@example.com",
            password_hash=pw_hash,
            full_name=f"Eval Rider {i}",
            role=UserRole.RIDER,
        )
        db.add(user)
        await db.flush()
        rider = Rider(
            user_id=user.id,
            name=user.full_name,
            capacity=payload.rider_capacity,
            last_lat=payload.near.lat + random.uniform(-0.015, 0.015),
            last_lng=payload.near.lng + random.uniform(-0.015, 0.015),
        )
        db.add(rider)
        await db.flush()
        token = create_access_token(
            subject=str(user.id),
            role=UserRole.RIDER.value,
            extra_claims={"actor_id": str(rider.id)},
        )
        riders_out.append(EvalRiderItem(id=rider.id, token=token, capacity=rider.capacity))

    for i in range(payload.restaurants):
        user = User(
            email=f"eval_rest_{tag}_{i}@example.com",
            password_hash=pw_hash,
            full_name=f"Eval Owner {i}",
            role=UserRole.RESTAURANT,
        )
        db.add(user)
        await db.flush()
        rest = Restaurant(
            owner_id=user.id,
            name=f"Eval Restaurant {i}",
            lat=payload.near.lat + random.uniform(-0.015, 0.015),
            lng=payload.near.lng + random.uniform(-0.015, 0.015),
            prep_time_minutes=10,
        )
        db.add(rest)
        await db.flush()
        token = create_access_token(
            subject=str(user.id),
            role=UserRole.RESTAURANT.value,
            extra_claims={"actor_id": str(rest.id)},
        )
        restaurants_out.append(EvalActorTokenItem(id=rest.id, token=token))

    for i in range(payload.customers):
        user = User(
            email=f"eval_cust_{tag}_{i}@eval.tomato.local",
            password_hash=pw_hash,
            full_name=f"Eval Customer {i}",
            role=UserRole.CUSTOMER,
        )
        db.add(user)
        await db.flush()
        token = create_access_token(
            subject=str(user.id),
            role=UserRole.CUSTOMER.value,
            extra_claims={"actor_id": str(user.id)},
        )
        customers_out.append(EvalActorTokenItem(id=user.id, token=token))

    await db.commit()
    return EvalActorsBulkResponse(
        riders=riders_out,
        restaurants=restaurants_out,
        customers=customers_out,
    )
