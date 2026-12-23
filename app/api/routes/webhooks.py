from fastapi import APIRouter, Depends, Header, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import UnauthorizedError
from app.core.security import verify_webhook_signature
from app.database import get_db
from app.redis_client import get_redis
from app.schemas.order import PaymentWebhookPayload
from app.services.order_service import process_payment_webhook

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/payment")
async def payment_webhook(
    request: Request,
    x_signature: str | None = Header(default=None, alias="X-Signature"),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> dict:
    raw_body = await request.body()
    if not verify_webhook_signature(raw_body, x_signature):
        raise UnauthorizedError("Invalid webhook signature")

    payload = PaymentWebhookPayload.model_validate_json(raw_body)
    return await process_payment_webhook(
        db=db,
        redis=redis,
        event_id=payload.event_id,
        event_type=payload.event_type,
        order_id=payload.order_id,
    )
