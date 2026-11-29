"""Normalized agent conversations and durable chat runs."""

import uuid
from datetime import datetime

from sqlalchemy import JSON, UUID, DateTime, ForeignKey, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from app.entities.base import Base


class AgentSession(Base):
    """A private chat conversation with its own persisted message history."""

    __tablename__ = "agent_session"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("user.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    pinned: Mapped[bool] = mapped_column(default=False, server_default=false())
    archived: Mapped[bool] = mapped_column(default=False, server_default=false())


class AgentRun(Base):
    """One durable turn, with a stable invocation and terminal notification state."""

    __tablename__ = "agent_run"
    __table_args__ = (UniqueConstraint("session_id", "request_id"),)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID, ForeignKey("agent_session.id", ondelete="CASCADE"), index=True)
    request_id: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(250))
    prompt: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    invocation_id: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    notification_read: Mapped[bool] = mapped_column(default=False, server_default=false())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentConversation(Base):
    """Revision-checked conversation head persisted independently of a single run."""

    __tablename__ = "agent_conversation"
    head_id: Mapped[uuid.UUID | None] = mapped_column(UUID, index=True)
    revision: Mapped[str] = mapped_column(String(100))
    scope: Mapped[str | None] = mapped_column(String(250), index=True)
    record: Mapped[dict] = mapped_column(JSON)


class AgentConversationEntry(Base):
    """One immutable PydanticAI message, linked to the entry before it."""

    __tablename__ = "agent_conversation_entry"
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="message")
    message: Mapped[dict] = mapped_column(JSON)
