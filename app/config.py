from functools import lru_cache
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    APP_NAME: str = "Tomato Live"
    APP_ENV: str = "development"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    CORS_ALLOW_ORIGINS: str = "*"
    EVAL_HOOK_ENABLED: bool = False
    DEMO_MODE_ENABLED: bool = False
    SSE_MAX_DURATION_SECONDS: int = 45

    # Security & Auth
    JWT_SECRET_KEY: str = "change-me-in-production-use-at-least-32-chars-secret"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 1440
    PAYMENT_WEBHOOK_SECRET: str = "whsec_aiopen_r2_test"
    WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS: int = 300

    # PostgreSQL (Neon / local)
    DATABASE_URL: str = "postgresql+asyncpg://tomato:tomato@localhost:5432/tomato_live"
    DATABASE_SYNC_URL: str = "postgresql+psycopg2://tomato:tomato@localhost:5432/tomato_live"
    DB_SSL_REQUIRED: bool = False
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 20

    # Redis (Upstash rediss:// / local redis://)
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_GEO_KEY: str = "riders:geo"
    REDIS_STREAM_DISPATCH: str = "dispatch:orders"
    REDIS_DISPATCH_GROUP: str = "dispatch_workers"
    REDIS_SSE_CHANNEL_PREFIX: str = "order:events:"

    # Rider & Dispatch Configuration
    RIDER_HEARTBEAT_TTL_SECONDS: int = 60
    DISPATCH_SEARCH_RADIUS_KM: float = 8.0
    DISPATCH_OFFER_TTL_SECONDS: int = 30
    DISPATCH_MAX_RETRIES: int = 10
    DISPATCH_POLL_INTERVAL_MS: int = 100
    DISPATCH_WORKER_CONCURRENCY: int = 8
    DEFAULT_RIDER_CAPACITY: int = 2

    # Worker Polling Intervals (tunable for Upstash free-tier quotas)
    WORKER_OUTBOX_INTERVAL_SECONDS: float = 0.5
    WORKER_MAINTENANCE_INTERVAL_SECONDS: float = 2.0
    WORKER_HEARTBEAT_INTERVAL_SECONDS: float = 3.0
    WORKER_HEARTBEAT_TTL_SECONDS: int = 15

    # Rate Limiting
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_FAIL_OPEN: bool = True
    RATE_LIMIT_ORDERS_PER_MIN: int = 300
    RATE_LIMIT_LOCATION_PER_MIN: int = 600
    RATE_LIMIT_AUTH_PER_MIN: int = 120
    RATE_LIMIT_SUPPORT_PER_MIN: int = 60
    RATE_LIMIT_EVAL_PER_MIN: int = 60

    # Route-Aware Batching
    BATCHING_ENABLED: bool = False
    BATCHING_MAX_DETOUR_KM: float = 3.0
    BATCHING_MAX_DELAY_MINUTES: float = 10.0

    # Surge-Aware Dispatch
    SURGE_ENABLED: bool = False
    SURGE_MAX_RADIUS_KM: float = 15.0
    SURGE_DEMAND_THRESHOLD: float = 1.5

    # AI Support (Groq OpenAI-compatible default)
    LLM_PROVIDER: str = "groq"
    LLM_API_URL: str = "https://api.groq.com/openai/v1/chat/completions"
    LLM_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    LLM_MODEL: str = "openai/gpt-oss-20b"
    LLM_TIMEOUT_SECONDS: float = 15.0
    LLM_MAX_TOKENS: int = 512
    LLM_MAX_TOOL_ROUNDS: int = 3

    @model_validator(mode="after")
    def normalize_database_urls(self) -> "Settings":
        """Normalize Neon/provider postgres:// or postgresql:// URLs for asyncpg and psycopg2."""
        self.REDIS_URL = self.REDIS_URL.strip().strip('"').strip("'")
        raw_url = self.DATABASE_URL.strip().strip('"').strip("'")
        if raw_url.startswith("postgres://"):
            raw_url = "postgresql+asyncpg://" + raw_url[len("postgres://") :]
        elif raw_url.startswith("postgresql://"):
            raw_url = "postgresql+asyncpg://" + raw_url[len("postgresql://") :]

        parsed = urlparse(raw_url)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        sslmode_vals = qs.pop("sslmode", [])
        qs.pop("channel_binding", None)

        if "require" in sslmode_vals or "neon.tech" in (parsed.hostname or ""):
            self.DB_SSL_REQUIRED = True

        clean_query = urlencode(qs, doseq=True)
        self.DATABASE_URL = urlunparse(parsed._replace(query=clean_query))

        if not self.LLM_API_KEY and self.GROQ_API_KEY:
            self.LLM_API_KEY = self.GROQ_API_KEY

        if "DATABASE_SYNC_URL" not in self.model_fields_set:
            sync_parsed = urlparse(
                raw_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
            )
            self.DATABASE_SYNC_URL = urlunparse(sync_parsed)
        else:
            s_url = self.DATABASE_SYNC_URL
            if s_url.startswith("postgres://"):
                s_url = "postgresql+psycopg2://" + s_url[len("postgres://") :]
            elif s_url.startswith("postgresql://"):
                s_url = "postgresql+psycopg2://" + s_url[len("postgresql://") :]
            self.DATABASE_SYNC_URL = s_url
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
