from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.metrics import metrics
from app.redis_client import get_redis
from app.schemas.common import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> HealthResponse:
    settings = get_settings()
    pg_status = "ok"
    redis_status = "ok"
    worker_active = False

    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        pg_status = "error"

    try:
        await redis.ping()
        hb = await redis.get("worker:heartbeat")
        worker_active = hb is not None
    except Exception:
        redis_status = "error"

    overall = "ok" if pg_status == "ok" and redis_status == "ok" else "degraded"
    return HealthResponse(
        status=overall,
        service=settings.APP_NAME,
        postgres=pg_status,
        redis=redis_status,
        worker_active=worker_active,
    )


@router.get("/metrics")
async def get_metrics() -> dict:
    return metrics.snapshot()
