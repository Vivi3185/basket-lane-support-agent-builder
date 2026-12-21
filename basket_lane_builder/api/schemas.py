"""Strict, minimal request and response schemas for the customer API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartConversationRequest(StrictSchema):
    message: str = Field(min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def reject_blank_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class ConversationMessageRequest(StrictSchema):
    message: str = Field(min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def reject_blank_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class ConversationReplyResponse(StrictSchema):
    conversation_id: str
    reply: str
    intent: str
    version: int
    confirmation_pending: bool
    handed_off: bool


class ConversationStatusResponse(StrictSchema):
    conversation_id: str
    status: str
    intent: str
    version: int


class HealthResponse(StrictSchema):
    status: str


class ErrorBody(StrictSchema):
    code: str
    message: str


class ErrorResponse(StrictSchema):
    error: ErrorBody
