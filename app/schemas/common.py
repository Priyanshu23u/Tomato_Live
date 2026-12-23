from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    service: str
    postgres: str
    redis: str
    worker_active: bool | None = None
