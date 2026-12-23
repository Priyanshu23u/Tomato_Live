import asyncio
import json
import uuid

from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.config import get_settings
from app.core.deps import get_current_user
from app.database import get_db
from app.models.order import OrderStatus
from app.models.user import User
from app.redis_client import get_redis
from app.services.order_service import get_order_for_user, get_order_tracking

router = APIRouter(prefix="/orders", tags=["tracking"])


@router.get("/{order_id}/events")
async def stream_order_events(
    order_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> EventSourceResponse:
    await get_order_for_user(db, order_id, current_user)
    initial = await get_order_tracking(db, order_id)
    settings = get_settings()
    channel = f"{settings.REDIS_SSE_CHANNEL_PREFIX}{order_id}"

    async def event_generator():
        if initial.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
            yield {
                "event": "snapshot",
                "data": json.dumps(initial.model_dump(mode="json")),
            }
            return

        pubsub = redis.pubsub()
        await pubsub.subscribe(channel)
        yield {
            "event": "snapshot",
            "data": json.dumps(initial.model_dump(mode="json")),
        }
        try:
            while True:
                if await request.is_disconnected():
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

    return EventSourceResponse(event_generator())
