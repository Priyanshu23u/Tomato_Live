import logging
from urllib.parse import urlparse

from redis.asyncio import Redis

from app.config import get_settings

_redis_client: Redis | None = None


def get_redis() -> Redis:
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = Redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            max_connections=100,
            socket_connect_timeout=5.0,
            socket_timeout=15.0,
            retry_on_timeout=True,
        )
    return _redis_client


async def verify_redis_startup(logger: logging.Logger) -> bool:
    """Log safe Redis target metadata (no credentials) and check initial connectivity."""
    settings = get_settings()
    parsed = urlparse(settings.REDIS_URL)
    meta = {
        "runtime_env": settings.APP_ENV,
        "redis_source": settings.REDIS_URL_SOURCE,
        "scheme": parsed.scheme,
        "host": parsed.hostname,
        "port": parsed.port,
    }
    try:
        ok = bool(await get_redis().ping())
        logger.info("Redis startup check", extra={"extra_data": {**meta, "connected": ok}})
        return ok
    except Exception as exc:
        logger.warning(
            "Redis startup check failed",
            extra={"extra_data": {**meta, "connected": False, "error": exc.__class__.__name__}},
        )
        return False


async def close_redis() -> None:
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
