from functools import lru_cache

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
    EVAL_HOOK_ENABLED: bool = True

    # Security & Auth
    JWT_SECRET_KEY: str = "change-me-in-production-use-at-least-32-chars-secret"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 1440
    PAYMENT_WEBHOOK_SECRET: str = "whsec_aiopen_r2_test"
    WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS: int = 300

    # PostgreSQL
    DATABASE_URL: str = "postgresql+asyncpg://tomato:tomato@localhost:5432/tomato_live"
    DATABASE_SYNC_URL: str = "postgresql+psycopg2://tomato:tomato@localhost:5432/tomato_live"
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 20

    # Redis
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

    # Rate Limiting (Bonus 1)
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_FAIL_OPEN: bool = True
    RATE_LIMIT_ORDERS_PER_MIN: int = 300
    RATE_LIMIT_LOCATION_PER_MIN: int = 600
    RATE_LIMIT_AUTH_PER_MIN: int = 120
    RATE_LIMIT_SUPPORT_PER_MIN: int = 60
    RATE_LIMIT_EVAL_PER_MIN: int = 60

    # Route-Aware Batching (Bonus 2)
    BATCHING_ENABLED: bool = False
    BATCHING_MAX_DETOUR_KM: float = 3.0
    BATCHING_MAX_DELAY_MINUTES: float = 10.0

    # Surge-Aware Dispatch (Bonus 3)
    SURGE_ENABLED: bool = False
    SURGE_MAX_RADIUS_KM: float = 15.0
    SURGE_DEMAND_THRESHOLD: float = 1.5

    # AI Support
    LLM_API_URL: str = ""
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gpt-4o-mini"


@lru_cache
def get_settings() -> Settings:
    return Settings()
