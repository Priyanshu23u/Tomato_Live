import uuid

from pydantic import AliasChoices, BaseModel, Field


class SupportChatRequest(BaseModel):
    message: str = Field(
        min_length=1,
        max_length=2000,
        validation_alias=AliasChoices("message", "question"),
    )
    order_id: uuid.UUID | None = None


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
    tool_calls: list[ToolCallTrace] = Field(default_factory=list)
