import asyncio
import logging
import os
import signal
import uuid

from redis.exceptions import ResponseError
from sqlalchemy import select

from app.config import get_settings
from app.database import close_db, get_session_factory
from app.logging_config import setup_logging
from app.models.order import Order, OrderStatus
from app.redis_client import close_redis, get_redis
from app.services.dispatch_service import assign_order_transactionally, expire_stale_offers

logger = logging.getLogger("tomato.worker")


async def ensure_consumer_group() -> None:
    settings = get_settings()
    redis = get_redis()
    try:
        await redis.xgroup_create(
            name=settings.REDIS_STREAM_DISPATCH,
            groupname=settings.REDIS_DISPATCH_GROUP,
            id="0",
            mkstream=True,
        )
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


async def process_message(msg_id: str, fields: dict, consumer_name: str) -> None:
    settings = get_settings()
    redis = get_redis()
    factory = get_session_factory()
    order_id_str = fields.get("order_id")
    if not order_id_str:
        await redis.xack(settings.REDIS_STREAM_DISPATCH, settings.REDIS_DISPATCH_GROUP, msg_id)
        return

    order_id = uuid.UUID(order_id_str)
    async with factory() as db:
        outcome, _ = await assign_order_transactionally(db, redis, order_id)

        if outcome in ("assigned", "already_assigned", "not_dispatching", "not_found"):
            await redis.xack(settings.REDIS_STREAM_DISPATCH, settings.REDIS_DISPATCH_GROUP, msg_id)
            return

        # Retry or DLQ
        res = await db.execute(select(Order).where(Order.id == order_id))
        order = res.scalar_one_or_none()
        attempts = order.dispatch_attempts if order else settings.DISPATCH_MAX_RETRIES

        if attempts >= settings.DISPATCH_MAX_RETRIES:
            if order is not None and order.status == OrderStatus.DISPATCHING:
                order.status = OrderStatus.FAILED
                await db.commit()
            await redis.xadd(
                f"{settings.REDIS_STREAM_DISPATCH}:dlq",
                {"order_id": order_id_str, "reason": outcome},
            )
            await redis.xack(settings.REDIS_STREAM_DISPATCH, settings.REDIS_DISPATCH_GROUP, msg_id)
            logger.warning(
                "Order moved to DLQ",
                extra={"extra_data": {"order_id": order_id_str, "reason": outcome}},
            )
        else:
            # Re-enqueue with small backoff and ack current message
            await asyncio.sleep(0.25)
            await redis.xadd(settings.REDIS_STREAM_DISPATCH, {"order_id": order_id_str})
            await redis.xack(settings.REDIS_STREAM_DISPATCH, settings.REDIS_DISPATCH_GROUP, msg_id)


async def reclaim_pending_messages(consumer_name: str) -> None:
    """Recover unacknowledged messages from crashed workers using XAUTOCLAIM."""
    settings = get_settings()
    redis = get_redis()
    try:
        res = await redis.xautoclaim(
            name=settings.REDIS_STREAM_DISPATCH,
            groupname=settings.REDIS_DISPATCH_GROUP,
            consumername=consumer_name,
            min_idle_time=5000,
            start_id="0-0",
            count=20,
        )
        # xautoclaim returns (next_start_id, [(msg_id, fields), ...], deleted_ids)
        messages = res[1] if len(res) > 1 else []
        for msg_id, fields in messages:
            await process_message(msg_id, fields, consumer_name)
    except Exception as exc:
        logger.error("Error reclaiming pending messages: %s", exc)


async def worker_heartbeat_loop(stop_event: asyncio.Event, consumer_name: str) -> None:
    redis = get_redis()
    while not stop_event.is_set():
        await redis.setex("worker:heartbeat", 10, consumer_name)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=3.0)
        except TimeoutError:
            pass


async def maintenance_loop(stop_event: asyncio.Event, consumer_name: str) -> None:
    factory = get_session_factory()
    while not stop_event.is_set():
        try:
            async with factory() as db:
                await expire_stale_offers(db)
            await reclaim_pending_messages(consumer_name)
        except Exception as exc:
            logger.error("Maintenance loop error: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=3.0)
        except TimeoutError:
            pass


async def run_worker() -> None:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)
    consumer_name = f"worker-{os.getpid()}"
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await ensure_consumer_group()
    logger.info("Dispatch worker started", extra={"extra_data": {"consumer": consumer_name}})

    # Reclaim any messages left behind before startup
    await reclaim_pending_messages(consumer_name)

    hb_task = asyncio.create_task(worker_heartbeat_loop(stop_event, consumer_name))
    maint_task = asyncio.create_task(maintenance_loop(stop_event, consumer_name))
    sem = asyncio.Semaphore(settings.DISPATCH_WORKER_CONCURRENCY)
    redis = get_redis()

    async def _bounded_process(mid: str, flds: dict) -> None:
        async with sem:
            try:
                await process_message(mid, flds, consumer_name)
            except Exception as exc:
                logger.exception("Failed processing message %s: %s", mid, exc)

    in_flight: set[asyncio.Task] = set()
    try:
        while not stop_event.is_set():
            entries = await redis.xreadgroup(
                groupname=settings.REDIS_DISPATCH_GROUP,
                consumername=consumer_name,
                streams={settings.REDIS_STREAM_DISPATCH: ">"},
                count=settings.DISPATCH_WORKER_CONCURRENCY,
                block=settings.DISPATCH_POLL_INTERVAL_MS,
            )
            if not entries:
                continue
            for _stream, messages in entries:
                for msg_id, fields in messages:
                    t = asyncio.create_task(_bounded_process(msg_id, fields))
                    in_flight.add(t)
                    t.add_done_callback(in_flight.discard)
    finally:
        stop_event.set()
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)
        hb_task.cancel()
        maint_task.cancel()
        await asyncio.gather(hb_task, maint_task, return_exceptions=True)
        await close_redis()
        await close_db()
        logger.info("Dispatch worker stopped cleanly")


if __name__ == "__main__":
    asyncio.run(run_worker())
