"""SQL stores for agent conversations, durable runs, and notifications."""

from abc import abstractmethod
from datetime import UTC, datetime
from typing import TYPE_CHECKING, override

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.clients.database import CrudStore, SQLStore
from app.config import settings
from app.entities.agents import AgentConversation, AgentRun
from app.entities.users import User
from app.exceptions import ConflictError

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession


class AgentConversationStore(CrudStore[AgentConversation]):
    """Conversation metadata operations used by the service and Restate handler."""

    @abstractmethod
    async def conversations(self, user_id: uuid.UUID) -> list[AgentConversation]:
        """List conversations owned by a user."""


class SQLAgentConversationStore(AgentConversationStore, SQLStore[AgentConversation]):
    """Keep conversation metadata and list queries outside the service layer."""

    def __init__(self, db: AsyncSession) -> None:
        """Use the request or durable invocation's database session."""
        super().__init__(db, AgentConversation)

    @override
    async def conversations(self, user_id: uuid.UUID) -> list[AgentConversation]:
        """List owned conversations in recency order."""
        return list(
            await self.db.scalars(
                select(AgentConversation)
                .where(AgentConversation.user_id == user_id, AgentConversation.archived.is_(False))
                .order_by(AgentConversation.updated_at.desc())
            )
        )


class AgentRunStore(CrudStore[AgentRun]):
    """Durable run operations used by the service and Restate handler."""

    @abstractmethod
    async def request(self, conversation_id: uuid.UUID, request_id: str) -> AgentRun | None:
        """Find an earlier idempotent submission."""

    @abstractmethod
    async def create_run(self, turn: AgentRun) -> AgentRun:
        """Deduplicate concurrent submissions and persist the turn."""

    @abstractmethod
    async def start(self, run: AgentRun) -> None:
        """Transition a run to running."""

    @abstractmethod
    async def finish(self, run: AgentRun) -> None:
        """Commit a successful terminal state."""

    @abstractmethod
    async def fail(self, run: AgentRun, message: str) -> None:
        """Commit a failed or cancelled terminal state."""

    @abstractmethod
    async def notifications(self, user_id: uuid.UUID) -> list[AgentRun]:
        """List unread terminal turns owned by a user."""

    @abstractmethod
    async def runs(self, conversation_id: uuid.UUID) -> list[AgentRun]:
        """List turns belonging to a conversation."""

    @abstractmethod
    async def active_run(self, conversation_id: uuid.UUID) -> AgentRun | None:
        """Find a pending or running turn."""


class SQLAgentRunStore(AgentRunStore, SQLStore[AgentRun]):
    """Keep durable run writes and notification queries outside the service layer."""

    def __init__(self, db: AsyncSession) -> None:
        """Use the request or durable invocation's database session."""
        super().__init__(db, AgentRun)

    @override
    async def request(self, conversation_id: uuid.UUID, request_id: str) -> AgentRun | None:
        """Find an earlier idempotent submission."""
        return await self.db.scalar(
            select(AgentRun).where(AgentRun.conversation_id == conversation_id, AgentRun.request_id == request_id)
        )

    @override
    async def create_run(self, turn: AgentRun) -> AgentRun:
        """Atomically deduplicate concurrent submissions by conversation/request ID."""
        conversation = await self.db.get(AgentConversation, turn.conversation_id)
        if conversation is None:
            raise RuntimeError("Conversation was not found")
        await self.db.execute(select(User.id).where(User.id == conversation.user_id).with_for_update())
        existing = await self.request(turn.conversation_id, turn.request_id)
        if existing is not None:
            await self.db.commit()
            return existing
        count = await self.db.scalar(
            select(func.count())
            .select_from(AgentRun)
            .join(AgentConversation)
            .where(
                AgentConversation.user_id == conversation.user_id,
                AgentRun.status.in_(["pending", "running"]),
            )
        )
        if count is not None and count >= settings.AGENTS_MAX_ACTIVE_RUNS:
            await self.db.rollback()
            raise ConflictError("Too many active agent runs")
        await self.db.execute(
            insert(AgentRun)
            .values(
                id=turn.id,
                conversation_id=turn.conversation_id,
                request_id=turn.request_id,
                prompt=turn.prompt,
                model=turn.model,
                status="pending",
            )
            .on_conflict_do_nothing(index_elements=[AgentRun.conversation_id, AgentRun.request_id])
        )
        await self.db.commit()
        stored = await self.request(turn.conversation_id, turn.request_id)
        if stored is None:
            raise RuntimeError("Turn submission was not persisted")
        return stored

    @override
    async def start(self, run: AgentRun) -> None:
        """Transition to running only inside the journaled start callback."""
        if run.status in {"completed", "failed", "cancelled"}:
            return
        run.status = "running"
        await self.update(run)

    @override
    async def finish(self, run: AgentRun) -> None:
        """Commit the successful terminal state exactly once."""
        persisted = await self.db.scalar(select(AgentRun.status).where(AgentRun.id == run.id))
        if persisted == "completed":
            return
        run.status = "completed"
        run.finished_at = datetime.now(UTC)
        await self.db.commit()

    @override
    async def fail(self, run: AgentRun, message: str) -> None:
        """Persist terminal failure for conversation notifications."""
        run.status = "cancelled" if message == "RunCancelled" else "failed"
        run.error = message
        run.finished_at = datetime.now(UTC)
        await self.db.commit()

    @override
    async def notifications(self, user_id: uuid.UUID) -> list[AgentRun]:
        """Return completed and failed turns only to their conversation owner."""
        return list(
            await self.db.scalars(
                select(AgentRun)
                .join(AgentConversation)
                .where(
                    AgentConversation.user_id == user_id,
                    AgentRun.status.in_(["completed", "failed"]),
                    AgentRun.notification_read.is_(False),
                )
                .order_by(AgentRun.finished_at.desc())
                .limit(50)
            )
        )

    @override
    async def runs(self, conversation_id: uuid.UUID) -> list[AgentRun]:
        """Read turns in execution order for reconnect and notifications."""
        return list(
            await self.db.scalars(
                select(AgentRun).where(AgentRun.conversation_id == conversation_id).order_by(AgentRun.created_at)
            )
        )

    @override
    async def active_run(self, conversation_id: uuid.UUID) -> AgentRun | None:
        """Find work that should survive a browser refresh."""
        return await self.db.scalar(
            select(AgentRun)
            .where(AgentRun.conversation_id == conversation_id, AgentRun.status.in_(["pending", "running"]))
            .order_by(AgentRun.created_at)
            .limit(1)
        )
