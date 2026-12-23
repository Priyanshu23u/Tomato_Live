from fastapi import APIRouter

from app.api.routes import (
    actors,
    auth,
    dispatch,
    health,
    orders,
    riders,
    support,
    tracking,
    webhooks,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(actors.router)
api_router.include_router(orders.router)
api_router.include_router(webhooks.router)
api_router.include_router(riders.router)
api_router.include_router(dispatch.router)
api_router.include_router(tracking.router)
api_router.include_router(support.router)
