import uuid
from typing import Literal

from pydantic import AliasChoices, BaseModel, Field


class SupportHistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=1000)


class SupportChatRequest(BaseModel):
    message: str = Field(
        min_length=1,
        max_length=2000,
        validation_alias=AliasChoices("message", "question"),
    )
    order_id: uuid.UUID | None = None
    history: list[SupportHistoryMessage] = Field(default_factory=list, max_length=10)


class ToolCallTrace(BaseModel):
    tool_name: str
    arguments: dict
    result: dict


class SupportChatResponse(BaseModel):
    reply: str
    answer: str = ""
    facts: dict = Field(default_factory=dict)
    grounded: bool = True
    mode: str
    provider: str | None = None
    model: str | None = None
    fallback_reason: str | None = None
    rounds: int = 0
    latency_ms: float | None = None
    tool_calls: list[ToolCallTrace] = Field(default_factory=list)
