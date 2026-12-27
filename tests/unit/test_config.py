import pytest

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


def test_redis_local_only_and_local_with_upstash(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.delenv("VERCEL_URL", raising=False)
    monkeypatch.delenv("VERCEL_REGION", raising=False)

    s1 = Settings(_env_file=None, APP_ENV="development", REDIS_URL="redis://localhost:6380/0")
    assert s1.REDIS_URL == "redis://localhost:6380/0"
    assert s1.REDIS_URL_SOURCE == "REDIS_URL"

    # Local dev does NOT switch to hosted Upstash when UPSTASH_REDIS_URL is also in .env
    s2 = Settings(
        _env_file=None,
        APP_ENV="development",
        REDIS_URL="",
        UPSTASH_REDIS_URL="rediss://default:tok@sweeping-chigger-177992.upstash.io:6379",
    )
    assert s2.REDIS_URL == "redis://localhost:6379/0"
    assert s2.REDIS_URL_SOURCE == "default_localhost"

    s3 = Settings(
        _env_file=None,
        APP_ENV="development",
        REDIS_URL="redis://localhost:6380/0",
        UPSTASH_REDIS_URL="rediss://default:tok@sweeping-chigger-177992.upstash.io:6379",
    )
    assert s3.REDIS_URL == "redis://localhost:6380/0"
    assert s3.REDIS_URL_SOURCE == "REDIS_URL"


def test_redis_hosted_resolution_and_quotes(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)

    # Hosted REDIS_URL only
    s1 = Settings(
        _env_file=None,
        APP_ENV="production",
        REDIS_URL='"rediss://default:tok@sweeping-chigger-177992.upstash.io:6379"',
    )
    assert s1.REDIS_URL == "rediss://default:tok@sweeping-chigger-177992.upstash.io:6379"
    assert s1.REDIS_URL_SOURCE == "REDIS_URL"

    # Hosted UPSTASH_REDIS_URL only (VERCEL=1 even if APP_ENV=development)
    monkeypatch.setenv("VERCEL", "1")
    s2 = Settings(
        _env_file=None,
        APP_ENV="development",
        REDIS_URL="",
        UPSTASH_REDIS_URL="'rediss://default:tok@sweeping-chigger-177992.upstash.io:6379'",
    )
    assert s2.REDIS_URL == "rediss://default:tok@sweeping-chigger-177992.upstash.io:6379"
    assert s2.REDIS_URL_SOURCE == "UPSTASH_REDIS_URL"

    # Both configured in hosted production -> prefers explicit valid REDIS_URL
    s3 = Settings(
        _env_file=None,
        APP_ENV="production",
        REDIS_URL="rediss://default:a@explicit.upstash.io:6379",
        UPSTASH_REDIS_URL="rediss://default:b@sweeping-chigger-177992.upstash.io:6379",
    )
    assert s3.REDIS_URL == "rediss://default:a@explicit.upstash.io:6379"
    assert s3.REDIS_URL_SOURCE == "REDIS_URL"

    # Localhost REDIS_URL with hosted UPSTASH_REDIS_URL in production -> falls back to Upstash
    s4 = Settings(
        _env_file=None,
        APP_ENV="production",
        REDIS_URL="redis://localhost:6379/0",
        UPSTASH_REDIS_URL="rediss://default:tok@sweeping-chigger-177992.upstash.io:6379",
    )
    assert s4.REDIS_URL == "rediss://default:tok@sweeping-chigger-177992.upstash.io:6379"
    assert s4.REDIS_URL_SOURCE == "UPSTASH_REDIS_URL"


def test_redis_missing_in_hosted_production_raises(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    with pytest.raises(ValueError, match="non-localhost"):
        Settings(_env_file=None, APP_ENV="production", REDIS_URL="", UPSTASH_REDIS_URL="   ")

    with pytest.raises(ValueError, match="non-localhost"):
        Settings(
            _env_file=None,
            APP_ENV="production",
            REDIS_URL="redis://localhost:6379/0",
            UPSTASH_REDIS_URL="",
        )
