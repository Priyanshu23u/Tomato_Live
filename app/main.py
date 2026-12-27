from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from app.api.routes.eval_contract import router as eval_router
from app.api.routes.frontend_api import router as frontend_router
from app.api.routes.health import router as health_router
from app.config import get_settings
from app.database import close_db
from app.logging_config import setup_logging
from app.redis_client import close_redis


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)
    yield
    await close_redis()
    await close_db()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.APP_NAME,
        version="1.0.0",
        description="Real-time food delivery dispatch, live tracking, and grounded AI support",
        lifespan=lifespan,
    )
    allow_origins = [o.strip() for o in settings.CORS_ALLOW_ORIGINS.split(",") if o.strip()] or [
        "*"
    ]
    allow_origins = [o.strip() for o in settings.CORS_ALLOW_ORIGINS.split(",") if o.strip()] or [
        "*"
    ]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Expose /health at root, evaluator /api contract, frontend helpers, and /api/v1
    application.include_router(health_router)
    application.include_router(eval_router)
    application.include_router(frontend_router)
    application.include_router(api_router)

    public_dir = Path(__file__).resolve().parent.parent / "public"
    if public_dir.is_dir():
        application.mount("/", StaticFiles(directory=str(public_dir), html=True), name="public")
    return application


app = create_app()
