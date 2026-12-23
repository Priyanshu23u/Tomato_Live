import json
import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis

from app.config import get_settings


async def publish_order_event(
    redis: Redis,
    order_id: uuid.UUID,
    event_type: str,
    payload: dict,
) -> None:
    settings = get_settings()
    channel = f"{settings.REDIS_SSE_CHANNEL_PREFIX}{order_id}"
    message = json.dumps(
        {
            "event": event_type,
            "order_id": str(order_id),
            "timestamp": datetime.now(UTC).isoformat(),
            **payload,
        }
    )
    await redis.publish(channel, message)
