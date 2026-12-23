import os

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://tomato:tomato@postgres:5432/tomato_live"
)
os.environ.setdefault(
    "DATABASE_SYNC_URL", "postgresql+psycopg2://tomato:tomato@postgres:5432/tomato_live"
)
os.environ.setdefault("REDIS_URL", "redis://redis:6379/0")

from app.database import close_db  # noqa: E402
from app.main import app  # noqa: E402
from app.redis_client import close_redis  # noqa: E402


@pytest_asyncio.fixture
async def client() -> AsyncClient:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    await close_redis()
    await close_db()
