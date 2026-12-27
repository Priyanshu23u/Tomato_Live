import os

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("EVAL_HOOK_ENABLED", "true")
os.environ.setdefault("DEMO_MODE_ENABLED", "true")
os.environ.setdefault("DB_SSL_REQUIRED", "false")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://tomato:tomato@postgres:5432/tomato_live"
)
os.environ.setdefault(
    "DATABASE_SYNC_URL", "postgresql+psycopg2://tomato:tomato@postgres:5432/tomato_live"
)
os.environ.setdefault("REDIS_URL", "redis://redis:6379/0")

from app.config import get_settings  # noqa: E402
from app.database import close_db  # noqa: E402
from app.main import app  # noqa: E402
from app.redis_client import close_redis  # noqa: E402


async def provision_eval_actors(client: AsyncClient, payload: dict) -> dict:
    """Provision evaluation actors and fail loudly on non-201 instead of KeyError."""
    resp = await client.post("/api/eval/actors", json=payload)
    assert resp.status_code == 201, (
        f"POST /api/eval/actors failed with {resp.status_code}: {resp.text[:300]}"
    )
    return resp.json()


@pytest_asyncio.fixture
async def client() -> AsyncClient:
    get_settings.cache_clear()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    await close_redis()
    await close_db()
    get_settings.cache_clear()
