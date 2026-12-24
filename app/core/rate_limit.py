import time
import uuid
from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status
from redis.asyncio import Redis

from app.config import get_settings
from app.core.deps import get_current_user
from app.models.user import User
from app.redis_client import get_redis

# Atomic sliding-window rate limiter in Redis using a sorted set.
# Returns [allowed (0 or 1), retry_after_seconds].
SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

redis.call('ZREMRANGEBYSCORE', key, 0, now_ms - window_ms)
local current = redis.call('ZCARD', key)
if current >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_ms = window_ms
    if oldest[2] then
        retry_ms = math.max(1000, (tonumber(oldest[2]) + window_ms) - now_ms)
    end
    return {0, math.ceil(retry_ms / 1000)}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return {1, 0}
"""


async def check_rate_limit(
    redis: Redis,
    scope: str,
    identifier: str,
    limit_per_minute: int,
) -> None:
    settings = get_settings()
    if not settings.RATE_LIMIT_ENABLED or limit_per_minute <= 0:
        return

    key = f"ratelimit:{scope}:{identifier}"
    now_ms = int(time.time() * 1000)
    window_ms = 60_000
    member = f"{now_ms}:{uuid.uuid4().hex[:8]}"

    try:
        res = await redis.eval(
            SLIDING_WINDOW_LUA,
            1,
            key,
            str(now_ms),
            str(window_ms),
            str(limit_per_minute),
            member,
        )
        allowed = int(res[0])
        retry_after = int(res[1])
    except Exception as exc:
        # Fail-open when Redis is unavailable unless configured otherwise
        if settings.RATE_LIMIT_FAIL_OPEN:
            return
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limiter unavailable",
        ) from exc

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded for {scope}",
            headers={"Retry-After": str(max(1, retry_after))},
        )


def rate_limit_ip(scope: str, limit_getter: Callable[[], int]) -> Callable:
    async def _dep(
        request: Request,
        redis: Redis = Depends(get_redis),
    ) -> None:
        ip = request.client.host if request.client else "unknown"
        await check_rate_limit(redis, scope, ip, limit_getter())

    return _dep


def rate_limit_actor(scope: str, limit_getter: Callable[[], int]) -> Callable:
    async def _dep(
        request: Request,
        user: User = Depends(get_current_user),
        redis: Redis = Depends(get_redis),
    ) -> None:
        ip = request.client.host if request.client else "unknown"
        await check_rate_limit(redis, scope, f"{user.id}:{ip}", limit_getter())

    return _dep
