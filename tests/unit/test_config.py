from app.config import Settings


def test_database_url_normalization(monkeypatch):
    monkeypatch.delenv("DATABASE_SYNC_URL", raising=False)
    monkeypatch.delenv("EVAL_HOOK_ENABLED", raising=False)
    s = Settings(
        _env_file=None,
        DATABASE_URL="postgres://user:pass@ep-cool-host.neon.tech/neondb?sslmode=require&channel_binding=require",
        REDIS_URL="rediss://default:pass@upstash.io:6379",
    )
    assert s.DATABASE_URL == "postgresql+asyncpg://user:pass@ep-cool-host.neon.tech/neondb"
    assert s.DB_SSL_REQUIRED is True
    assert s.DATABASE_SYNC_URL == (
        "postgresql+psycopg2://user:pass@ep-cool-host.neon.tech/neondb"
        "?sslmode=require&channel_binding=require"
    )
    assert s.EVAL_HOOK_ENABLED is False
