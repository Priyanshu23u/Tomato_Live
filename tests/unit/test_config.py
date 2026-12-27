from app.config import Settings


def test_database_url_normalization(monkeypatch):
    monkeypatch.delenv("DATABASE_SYNC_URL", raising=False)
    monkeypatch.delenv("EVAL_HOOK_ENABLED", raising=False)
    s = Settings(
        _env_file=None,
        DATABASE_URL="postgres://user:pass@postgres.railway.internal:5432/railway",
        REDIS_URL="redis://default:pass@redis.railway.internal:6379",
    )
    assert s.DATABASE_URL == (
        "postgresql+asyncpg://user:pass@postgres.railway.internal:5432/railway"
    )
    assert s.DATABASE_SYNC_URL == (
        "postgresql+psycopg2://user:pass@postgres.railway.internal:5432/railway"
    )
    assert s.EVAL_HOOK_ENABLED is False
