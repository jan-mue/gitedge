"""Authenticated agent workspace API contracts."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

ReasoningEffort = Literal["none", "low", "medium", "high"]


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
    """Idempotent run submission with a provider-qualified model."""

    request_id: uuid.UUID
    prompt: str = Field(min_length=1, max_length=100_000)
    model: str = Field(min_length=1, max_length=250)
    reasoning_effort: ReasoningEffort = "high"


class RunPublic(BaseModel):
    """Run state and durable invocation reference."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    conversation_id: uuid.UUID
    status: str
    invocation_id: str | None
    error: str | None
    prompt: str
    model: str
    reasoning_effort: ReasoningEffort
    created_at: datetime
    finished_at: datetime | None


class ConversationUpdate(BaseModel):
    """Persistent sidebar preferences."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    pinned: bool | None = None
    archived: bool | None = None


class CredentialCreate(BaseModel):
    """Provider settings and a secret that cannot be read back."""

    label: str = Field(min_length=1, max_length=200)
    secret: SecretStr | None = Field(default=None, max_length=100_000)
    base_url: str | None = Field(default=None, max_length=2000)


class CredentialPublic(BaseModel):
    """Safe provider connection metadata."""

    model_config = ConfigDict(from_attributes=True)
    provider: str
    label: str
    base_url: str | None = None


class ProviderPublic(BaseModel):
    """A configurable provider without any secret material."""

    provider: str
    label: str
    requires_base_url: bool
    secret_required: bool
    default_base_url: str | None = None
