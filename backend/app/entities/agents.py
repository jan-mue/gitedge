"""Normalized agent conversations, durable runs, and conversation messages."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, UUID, DateTime, ForeignKey, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.entities.base import Base
from app.entities.users import User


class AgentConversation(Base):
    """A private chat conversation, its UI metadata, and its conversation head."""

    __tablename__ = "agent_conversation"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("user.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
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
