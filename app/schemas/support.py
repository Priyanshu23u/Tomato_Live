import uuid

from pydantic import BaseModel, Field


class SupportChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    order_id: uuid.UUID | None = None


class ToolCallTrace(BaseModel):
    tool_name: str
    arguments: dict
    result: dict


class SupportChatResponse(BaseModel):
    reply: str
    grounded: bool = True
    mode: str
    tool_calls: list[ToolCallTrace] = Field(default_factory=list)
