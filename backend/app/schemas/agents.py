"""Authenticated agent workspace API contracts."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

ReasoningEffort = Literal["none", "low", "medium", "high"]


class EnvironmentCreate(BaseModel):
    """Create a repository collection and its setup instructions."""

    name: str = Field(min_length=1, max_length=200)
    repositories: list[str] = Field(min_length=1, max_length=20)
    setup_script: str = Field(default="", max_length=100_000)
    instructions: str = Field(default="", max_length=100_000)


class EnvironmentPublic(BaseModel):
    """Environment metadata without provider credentials."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    snapshot_id: str | None
    setup_script: str
    instructions: str
    repositories: list[str] = Field(default_factory=list)


class EnvironmentUpdate(BaseModel):
    """Edit setup configuration; the next setup run publishes a new base image."""

    name: str = Field(min_length=1, max_length=200)
    setup_script: str = Field(default="", max_length=100_000)
    instructions: str = Field(default="", max_length=100_000)


class ConversationCreate(BaseModel):
    """Start a setup or coding conversation inside an environment."""

    title: str = Field(min_length=1, max_length=200)
    environment_id: uuid.UUID
    kind: Literal["setup", "coding"] = "coding"


class ConversationPublic(BaseModel):
    """Conversation listing entry."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    environment_id: uuid.UUID | None = None
    title: str
    kind: Literal["setup", "coding"] = "coding"
    snapshot_id: str | None = None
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


class CredentialPublic(BaseModel):
    """Safe provider connection metadata."""

    model_config = ConfigDict(from_attributes=True)
    provider: str
    label: str
    base_url: str | None = None
    editable: bool = True


class ProviderPublic(BaseModel):
    """A provider without any secret material."""

    provider: str
    label: str
    editable: bool
    secret_required: bool
