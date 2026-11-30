"""Authenticated agent workspace API contracts."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):
    """Start a private chat conversation."""

    title: str = Field(min_length=1, max_length=200)


class ConversationPublic(BaseModel):
    """Conversation listing entry."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    title: str
    pinned: bool = False
    archived: bool = False
    active_run: uuid.UUID | None = None


class RunCreate(BaseModel):
    """Idempotent turn submission with a provider-qualified model."""

    request_id: uuid.UUID
    prompt: str = Field(min_length=1, max_length=100_000)
    model: str = Field(min_length=1, max_length=250)


class RunPublic(BaseModel):
    """Turn state and durable invocation reference."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    conversation_id: uuid.UUID
    status: str
    invocation_id: str | None
    error: str | None
    prompt: str
    model: str
    created_at: datetime
    finished_at: datetime | None


class ConversationUpdate(BaseModel):
    """Persistent sidebar preferences."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    pinned: bool | None = None
    archived: bool | None = None
