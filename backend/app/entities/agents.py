"""Normalized agent conversations, durable runs, and conversation messages."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    UUID,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.entities.base import Base
from app.entities.users import User


class AgentEnvironment(Base):
    """Repository collection and reusable setup image owned by one user."""

    __tablename__ = "agent_environment"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("user.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    snapshot_id: Mapped[str | None] = mapped_column(Text)
    setup_script: Mapped[str] = mapped_column(Text, default="")
    instructions: Mapped[str] = mapped_column(Text, default="")


class AgentEnvironmentRepository(Base):
    """Ordered, authorized repository membership of an environment."""

    __tablename__ = "agent_environment_repository"
    __table_args__ = (UniqueConstraint("environment_id", "repository_id"),)
    environment_id: Mapped[uuid.UUID] = mapped_column(
        UUID, ForeignKey("agent_environment.id", ondelete="CASCADE"), index=True
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("repository.id", ondelete="CASCADE"), index=True)
    revision: Mapped[str | None] = mapped_column(String(100))


class AgentConversation(Base):
    """A private setup or coding conversation, its UI metadata, and its conversation head."""

    __tablename__ = "agent_conversation"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("user.id", ondelete="CASCADE"), index=True)
    environment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID, ForeignKey("agent_environment.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="coding", server_default="coding")
    snapshot_id: Mapped[str | None] = mapped_column(Text)
    pinned: Mapped[bool] = mapped_column(default=False, server_default=false())
    archived: Mapped[bool] = mapped_column(default=False, server_default=false())
    head_id: Mapped[uuid.UUID | None] = mapped_column(UUID, index=True)
    revision: Mapped[str | None] = mapped_column(String(100))
    record: Mapped[dict | None] = mapped_column(JSON)
    user: Mapped[User] = relationship()
    runs: Mapped[list[AgentRun]] = relationship(back_populates="conversation", cascade="all, delete-orphan")
    messages: Mapped[list[AgentConversationMessage]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


class AgentRun(Base):
    """One durable run, with a stable invocation and terminal notification state."""

    __tablename__ = "agent_run"
    __table_args__ = (UniqueConstraint("conversation_id", "request_id"),)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID, ForeignKey("agent_conversation.id", ondelete="CASCADE"), index=True
    )
    request_id: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(250))
    reasoning_effort: Mapped[str] = mapped_column(String(20), default="high", server_default="high")
    prompt: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    invocation_id: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    conversation: Mapped[AgentConversation] = relationship(back_populates="runs")


class AgentTrace(Base):
    """Agent Trace record header; files and attributed ranges are separate rows."""

    __tablename__ = "agent_trace"
    run_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("agent_run.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("repository.id", ondelete="CASCADE"))
    version: Mapped[str] = mapped_column(String(20), default="0.1.0")
    vcs_type: Mapped[str] = mapped_column(String(20), default="git")
    revision: Mapped[str] = mapped_column(String(100))
    tool_name: Mapped[str] = mapped_column(String(100), default="gitedge")
    tool_version: Mapped[str] = mapped_column(String(30), default="0.1.0")


class AgentTraceRange(Base):
    """Per-file, per-conversation attribution, compatible with Agent Trace ranges."""

    __tablename__ = "agent_trace_range"
    __table_args__ = (CheckConstraint("start_line >= 1 AND end_line >= start_line", name="valid_lines"),)
    trace_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("agent_trace.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("agent_conversation.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(Text)
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    contributor_type: Mapped[str] = mapped_column(String(20), default="ai")
    model_id: Mapped[str | None] = mapped_column(String(250))
    content_hash: Mapped[str | None] = mapped_column(String(200))
    conversation_url: Mapped[str | None] = mapped_column(Text)


class AgentConversationMessage(Base):
    """One immutable PydanticAI message, linked to the message before it."""

    __tablename__ = "agent_conversation_message"
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID, ForeignKey("agent_conversation.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="message")
    message: Mapped[dict] = mapped_column(JSON)
    conversation: Mapped[AgentConversation] = relationship(back_populates="messages")


class AgentCredential(Base):
    """An account-owned provider connection with encrypted secret material."""

    __tablename__ = "agent_credential"
    __table_args__ = (UniqueConstraint("user_id", "provider"),)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("user.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(100))
    label: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str | None] = mapped_column(Text)
    encrypted_secret: Mapped[str | None] = mapped_column(Text)
