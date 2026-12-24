import logging
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.metrics import metrics
from app.models.outbox import OutboxEvent

logger = logging.getLogger("tomato.outbox")


async def publish_pending_outbox_events(
    db: AsyncSession,
    redis: Redis,
    batch_size: int = 50,
) -> int:
    """Relay unpublished OutboxEvent rows to Redis Streams using FOR UPDATE SKIP LOCKED."""
    settings = get_settings()
    now = datetime.now(UTC)

    res = await db.execute(
        select(OutboxEvent)
        .where(
            OutboxEvent.status == "PENDING",
            OutboxEvent.next_attempt_at <= now,
        )
        .order_by(OutboxEvent.created_at.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    events = res.scalars().all()
    if not events:
        return 0

    published_count = 0
    for ev in events:
        order_id_str = str(ev.payload.get("order_id", ev.aggregate_id))
        try:
            await redis.xadd(
                settings.REDIS_STREAM_DISPATCH,
                {"order_id": order_id_str, "outbox_id": str(ev.id)},
            )
            ev.status = "PUBLISHED"
            ev.published_at = datetime.now(UTC)
            published_count += 1
            metrics.inc("outbox_published")
        except Exception as exc:
            ev.attempts += 1
            backoff_sec = min(30, 2 ** min(ev.attempts, 5))
            ev.next_attempt_at = datetime.now(UTC) + timedelta(seconds=backoff_sec)
            metrics.inc("outbox_publish_errors")
            logger.warning("Outbox publish failed for %s: %s", ev.id, exc)

    await db.commit()
    return published_count
