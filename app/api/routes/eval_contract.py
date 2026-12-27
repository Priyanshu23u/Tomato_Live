import asyncio
import json
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.config import get_settings
from app.core.deps import get_current_user, require_roles
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.rate_limit import rate_limit_actor, rate_limit_ip
from app.core.security import verify_timestamped_webhook_signature
from app.database import get_db
from app.models.order import OrderStatus
from app.models.user import User, UserRole
from app.redis_client import get_redis
from app.schemas.auth import EvalActorsBulkRequest, EvalActorsBulkResponse
from app.schemas.dispatch import DispatchOfferResponse, RiderOfferItem, RiderOffersListResponse
from app.schemas.order import (
    EvaluatorPaymentWebhookPayload,
    OrderCreateRequest,
    OrderResponse,
    OrderStatusUpdateRequest,
)
from app.schemas.rider import RiderLocationUpdate, RiderResponse
from app.schemas.support import SupportChatRequest, SupportChatResponse
from app.services.auth_service import create_eval_actors_bulk
from app.services.dispatch_service import (
    accept_dispatch_offer,
    get_pending_offers_for_rider,
)
from app.services.order_service import (
    create_order,
    get_order_for_user,
    get_order_tracking,
    process_payment_webhook,
    transition_order_status,
)
from app.services.rider_service import update_rider_location
from app.services.support_service import handle_support_chat
from app.services.surge_service import compute_surge_snapshot

router = APIRouter(prefix="/api", tags=["evaluator-contract"])


@router.post(
    "/eval/actors",
    response_model=EvalActorsBulkResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(rate_limit_ip("eval_actors", lambda: get_settings().RATE_LIMIT_EVAL_PER_MIN))
    ],
)
async def eval_provision_actors(
    payload: EvalActorsBulkRequest,
    db: AsyncSession = Depends(get_db),
) -> EvalActorsBulkResponse:
    settings = get_settings()
    if not settings.EVAL_HOOK_ENABLED:
        raise ForbiddenError("Evaluation actor hook is disabled")
    return await create_eval_actors_bulk(db, payload)


@router.post(
    "/orders",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(rate_limit_actor("orders", lambda: get_settings().RATE_LIMIT_ORDERS_PER_MIN))
    ],
)
async def eval_create_order(
    payload: OrderCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(require_roles(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> OrderResponse:
    if not idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )
    return await create_order(
        db,
        redis,
        current_user,
        payload,
        idempotency_key=idempotency_key,
        route_path="/api/orders",
    )


@router.get("/orders/{order_id}", response_model=OrderResponse)
async def eval_get_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrderResponse:
    order = await get_order_for_user(db, order_id, current_user)
    return OrderResponse.model_validate(order)


@router.post("/orders/{order_id}/status", response_model=OrderResponse)
async def eval_update_order_status(
    order_id: uuid.UUID,
    payload: OrderStatusUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> OrderResponse:
    order = await transition_order_status(db, redis, order_id, payload.status, actor=current_user)
    return OrderResponse.model_validate(order)


@router.get("/orders/{order_id}/track")
async def eval_track_order_sse(
    order_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> EventSourceResponse:
    await get_order_for_user(db, order_id, current_user)
    settings = get_settings()
    channel = f"{settings.REDIS_SSE_CHANNEL_PREFIX}{order_id}"
    pubsub = redis.pubsub()
    await pubsub.subscribe(channel)
    initial = await get_order_tracking(db, order_id, redis=redis)

    async def event_generator():
        try:
            if initial.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
                yield {
                    "event": "snapshot",
                    "data": json.dumps(initial.model_dump(mode="json")),
                }
                return

            yield {
                "event": "snapshot",
                "data": json.dumps(initial.model_dump(mode="json")),
            }
            started_at = asyncio.get_running_loop().time()
            max_dur = max(10, settings.SSE_MAX_DURATION_SECONDS)
            while True:
                if await request.is_disconnected():
                    break
                if (asyncio.get_running_loop().time() - started_at) >= max_dur:
                    yield {"event": "reconnect", "data": json.dumps({"reason": "window_elapsed"})}
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg is not None and msg.get("data"):
                    data_str = msg["data"]
                    yield {"event": "update", "data": data_str}
                    try:
                        parsed = json.loads(data_str)
                        if parsed.get("status") in ("DELIVERED", "CANCELLED"):
                            break
                    except Exception:
                        pass
                else:
                    yield {"event": "heartbeat", "data": "{}"}
                    await asyncio.sleep(0.5)
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()

    return EventSourceResponse(
        event_generator(),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/riders/{rider_id}/location",
    response_model=RiderResponse,
    dependencies=[
        Depends(
            rate_limit_actor("rider_location", lambda: get_settings().RATE_LIMIT_LOCATION_PER_MIN)
        )
    ],
)
async def eval_update_rider_location(
    rider_id: uuid.UUID,
    payload: RiderLocationUpdate,
    current_user: User = Depends(require_roles(UserRole.RIDER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> RiderResponse:
    rider = await update_rider_location(db, redis, current_user, payload, target_rider_id=rider_id)
    return RiderResponse.model_validate(rider)


@router.get("/riders/{rider_id}/offers", response_model=RiderOffersListResponse)
async def eval_get_rider_offers(
    rider_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.RIDER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> RiderOffersListResponse:
    offers = await get_pending_offers_for_rider(db, current_user, target_rider_id=rider_id)
    return RiderOffersListResponse(
        offers=[
            RiderOfferItem(offer_id=o.id, order_id=o.order_id, expires_at=o.expires_at)
            for o in offers
        ]
    )


@router.post(
    "/riders/{rider_id}/offers/{offer_id}/accept",
    response_model=DispatchOfferResponse,
)
async def eval_accept_rider_offer(
    rider_id: uuid.UUID,
    offer_id: uuid.UUID,
    current_user: User = Depends(require_roles(UserRole.RIDER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> DispatchOfferResponse:
    offer = await accept_dispatch_offer(db, redis, offer_id, current_user, target_rider_id=rider_id)
    return DispatchOfferResponse.model_validate(offer)


@router.post("/payments/webhook")
async def eval_payment_webhook(
    request: Request,
    x_signature: str | None = Header(default=None, alias="X-Signature"),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> dict:
    raw_body = await request.body()
    ok, reason = verify_timestamped_webhook_signature(raw_body, x_signature)
    if not ok:
        raise UnauthorizedError(reason)

    payload = EvaluatorPaymentWebhookPayload.model_validate_json(raw_body)
    return await process_payment_webhook(
        db=db,
        redis=redis,
        event_id=payload.id,
        event_type=payload.type,
        order_id=payload.data.order_id,
        expected_amount=payload.data.amount,
        route_path="/api/payments/webhook",
    )


@router.post(
    "/support/ask",
    response_model=SupportChatResponse,
    dependencies=[
        Depends(rate_limit_actor("support", lambda: get_settings().RATE_LIMIT_SUPPORT_PER_MIN))
    ],
)
async def eval_support_ask(
    payload: SupportChatRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> SupportChatResponse:
    return await handle_support_chat(payload, db, redis, current_user)


@router.get("/dispatch/surge")
async def eval_surge_metrics(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await compute_surge_snapshot(db)
