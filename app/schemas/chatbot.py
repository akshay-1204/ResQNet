from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


ChatLanguage = Literal["auto", "en", "te", "hi"]
ChatRoute = Literal[
    "RAG", "OPERATIONAL", "HYBRID", "GENERAL", "CAPABILITY", "GUIDANCE", "EMERGENCY",
    "CLARIFICATION", "RESTRICTED",
]


class ConversationCreate(BaseModel):
    language: ChatLanguage = "auto"
    title: str | None = Field(default=None, min_length=1, max_length=160)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        return value or None


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=160)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Conversation title is required")
        return value


class ChatMessageCreate(BaseModel):
    turn_id: UUID
    content: str = Field(min_length=1, max_length=4000)
    language: ChatLanguage = "auto"

    @field_validator("content")
    @classmethod
    def clean_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message cannot be empty")
        return value


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role_scope: str
    title: str
    language: str
    created_at: datetime
    updated_at: datetime


class ChatMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    turn_id: UUID
    sender_type: str
    content: str
    response_status: str
    language: str
    query_route: ChatRoute | None = None
    source_metadata: dict[str, Any] | None = None
    created_at: datetime


class ConversationHistory(BaseModel):
    conversation: ConversationSummary
    messages: list[ChatMessageResponse]
    next_before_id: int | None = None


class ChatTurnResponse(BaseModel):
    conversation_id: int
    turn_id: UUID
    user_message: ChatMessageResponse
    assistant_message: ChatMessageResponse
    route: ChatRoute
    language: Literal["en", "te", "hi"]
    citations: list[dict[str, Any]] = Field(default_factory=list)
    operational_sources: list[dict[str, Any]] = Field(default_factory=list)
    operational_facts: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    retry_after_seconds: int | None = None


class ChatRouteResult(BaseModel):
    route: ChatRoute
    language: Literal["en", "te", "hi"]
    reason: str = Field(max_length=160)
    requested_tools: list[str] = Field(default_factory=list, max_length=12)


class ChatResponseEnvelope(BaseModel):
    assistant: Literal["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"]
    conversation_id: int
    turn: ChatTurnResponse
