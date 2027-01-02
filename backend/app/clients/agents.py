"""SQL stores for agent conversations, durable runs, and notifications."""

import uuid
from abc import abstractmethod
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast, override

from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError

from app.clients.database import CrudStore, SQLStore
from app.config import settings
from app.entities.agents import (
    AgentConversation,
    AgentConversationMessage,
    AgentEnvironment,
    AgentEnvironmentRepository,
    AgentRun,
)
from app.entities.users import User
from app.exceptions import ConflictError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession


class AgentConversationStore(CrudStore[AgentConversation]):
    """Conversation metadata operations used by the service and Restate handler."""

    @abstractmethod
    async def conversations(self, user_id: uuid.UUID) -> list[AgentConversation]:
        """List conversations owned by a user."""


class SQLAgentConversationStore(AgentConversationStore, SQLStore[AgentConversation]):
    """Keep conversation records, messages, and list queries outside the service layer."""

    def __init__(self, db: AsyncSession) -> None:
        """Use the request or durable invocation's database session."""
        super().__init__(db, AgentConversation)

    @override
    async def find(self, primary_key: uuid.UUID) -> AgentConversation | None:
        """Read the current row instead of a stale identity-mapped instance."""
        return await self.db.scalar(
            select(AgentConversation)
            .where(AgentConversation.id == primary_key)
            .execution_options(populate_existing=True)
        )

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

    async def find_records(self, *, scope: str | None, limit: int | None) -> list[AgentConversation]:
        """List conversation rows with records, newest first."""
        statement = (
            select(AgentConversation)
            .where(AgentConversation.revision.is_not(None))
            .order_by(AgentConversation.updated_at.desc())
        )
        if scope is not None:
            try:
                statement = statement.where(AgentConversation.user_id == uuid.UUID(scope))
            except ValueError:
                return []
        if limit is not None:
            statement = statement.limit(limit)
        return list(await self.db.scalars(statement.execution_options(populate_existing=True)))

    async def find_message(self, key: uuid.UUID) -> AgentConversationMessage | None:
        """Read one immutable conversation message."""
        return await self.db.scalar(
            select(AgentConversationMessage)
            .where(AgentConversationMessage.id == key)
            .execution_options(populate_existing=True)
        )

    async def find_message_history(
        self, head_id: uuid.UUID, *, limit: int | None = None
    ) -> list[AgentConversationMessage]:
        """Read the head's ancestor chain in chronological order with one query."""
        if limit is not None and limit <= 0:
            raise ValueError("query limit must be positive")
        history = (
            select(AgentConversationMessage.id, AgentConversationMessage.parent_id, literal(0).label("depth"))
            .where(AgentConversationMessage.id == head_id)
            .cte(recursive=True)
        )
        parents = select(
            AgentConversationMessage.id, AgentConversationMessage.parent_id, (history.c.depth + 1).label("depth")
        ).join(history, AgentConversationMessage.id == history.c.parent_id)
        if limit is not None:
            parents = parents.where(history.c.depth < limit - 1)
        history = history.union_all(parents)
        return list(
            await self.db.scalars(
                select(AgentConversationMessage)
                .join(history, AgentConversationMessage.id == history.c.id)
                .order_by(history.c.depth.desc())
                .execution_options(populate_existing=True)
            )
        )

    async def write_record(
        self,
        key: uuid.UUID,
        *,
        head_id: uuid.UUID | None,
        revision: str,
        record: dict[str, object],
        expected_revision: str | None,
        messages: Sequence[AgentConversationMessage],
    ) -> bool:
        """Commit a revision-guarded record and its new messages atomically."""
        values = {
            "head_id": head_id,
            "revision": revision,
            "record": record,
            "updated_at": datetime.now(UTC),
        }
        return await self._update_record(key, values, expected_revision=expected_revision, messages=messages)

    async def clear_record(self, key: uuid.UUID, *, expected_revision: str) -> bool:
        """Clear the record only while its revision still matches."""
        values = {"head_id": None, "revision": None, "record": None}
        return await self._update_record(key, values, expected_revision=expected_revision)

    async def _update_record(
        self,
        key: uuid.UUID,
        values: dict[str, object],
        *,
        expected_revision: str | None,
        messages: Sequence[AgentConversationMessage] = (),
    ) -> bool:
        """Apply a revision-guarded row update and commit its new messages."""
        condition = (
            AgentConversation.revision.is_(None)
            if expected_revision is None
            else AgentConversation.revision == expected_revision
        )
        try:
            result = cast(
                CursorResult,
                await self.db.execute(
                    update(AgentConversation).where(AgentConversation.id == key, condition).values(**values)
                ),
            )
            if result.rowcount != 1:
                await self.db.rollback()
                return False
            self.db.add_all(messages)
            await self.db.commit()
            return True
        except IntegrityError:
            await self.db.rollback()
            return False


class AgentRunStore(CrudStore[AgentRun]):
    """Durable run operations used by the service and Restate handler."""

    @abstractmethod
    async def request(self, conversation_id: uuid.UUID, request_id: str) -> AgentRun | None:
        """Find an earlier idempotent submission."""

    @abstractmethod
    async def create_run(self, agent_run: AgentRun) -> AgentRun:
        """Deduplicate concurrent submissions and persist the run."""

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
    async def runs(self, conversation_id: uuid.UUID) -> list[AgentRun]:
        """List runs belonging to a conversation."""

    @abstractmethod
    async def active_run(self, conversation_id: uuid.UUID) -> AgentRun | None:
        """Find a pending or running run."""


class SQLAgentRunStore(AgentRunStore, SQLStore[AgentRun]):
    """Keep durable run writes outside the service layer."""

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
    async def create_run(self, agent_run: AgentRun) -> AgentRun:
        """Atomically deduplicate concurrent submissions by conversation/request ID."""
        conversation = await self.db.get(AgentConversation, agent_run.conversation_id)
        if conversation is None:
            raise RuntimeError("Conversation was not found")
        await self.db.execute(select(User.id).where(User.id == conversation.user_id).with_for_update())
        existing = await self.request(agent_run.conversation_id, agent_run.request_id)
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
                id=agent_run.id,
                conversation_id=agent_run.conversation_id,
                request_id=agent_run.request_id,
                prompt=agent_run.prompt,
                model=agent_run.model,
                reasoning_effort=agent_run.reasoning_effort,
                status="pending",
            )
            .on_conflict_do_nothing(index_elements=[AgentRun.conversation_id, AgentRun.request_id])
        )
        await self.db.commit()
        stored = await self.request(agent_run.conversation_id, agent_run.request_id)
        if stored is None:
            raise RuntimeError("Run submission was not persisted")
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
        """Persist terminal failure without overwriting an earlier terminal state."""
        persisted = await self.db.scalar(select(AgentRun.status).where(AgentRun.id == run.id))
        if persisted in {"completed", "failed", "cancelled"}:
            return
        run.status = "cancelled" if message == "RunCancelled" else "failed"
        run.error = message
        run.finished_at = datetime.now(UTC)
        await self.db.commit()

    @override
    async def runs(self, conversation_id: uuid.UUID) -> list[AgentRun]:
        """Read runs in execution order for reconnect and notifications."""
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


class AgentEnvironmentStore(CrudStore[AgentEnvironment]):
    """Repository collections and reusable setup images."""

    @abstractmethod
    async def environments(self, user_id: uuid.UUID) -> list[AgentEnvironment]:
        """List environments owned by a user."""

    @abstractmethod
    async def repositories(self, environment_id: uuid.UUID) -> list[uuid.UUID]:
        """List repository members for permission checks and setup."""

    @abstractmethod
    async def create_environment(self, environment: AgentEnvironment, repositories: list[uuid.UUID]) -> None:
        """Persist an environment and its ordered repository members."""

    @abstractmethod
    async def memberships(self, environment_ids: list[uuid.UUID]) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """List environment and repository ID pairs for the selected environments."""


class SQLAgentEnvironmentStore(AgentEnvironmentStore, SQLStore[AgentEnvironment]):
    """Keep environment and membership persistence outside the service layer."""

    def __init__(self, db: AsyncSession) -> None:
        """Use the request or durable invocation's database session."""
        super().__init__(db, AgentEnvironment)

    @override
    async def environments(self, user_id: uuid.UUID) -> list[AgentEnvironment]:
        """List only environments owned by the authenticated user."""
        return list(await self.db.scalars(select(AgentEnvironment).where(AgentEnvironment.user_id == user_id)))

    @override
    async def create_environment(self, environment: AgentEnvironment, repositories: list[uuid.UUID]) -> None:
        """Persist a collection and its members atomically."""
        self.db.add(environment)
        self.db.add_all(
            [AgentEnvironmentRepository(environment_id=environment.id, repository_id=repo) for repo in repositories]
        )
        await self.db.commit()
        await self.db.refresh(environment)

    @override
    async def repositories(self, environment_id: uuid.UUID) -> list[uuid.UUID]:
        """Read members for permission rechecks before each run."""
        return list(
            await self.db.scalars(
                select(AgentEnvironmentRepository.repository_id).where(
                    AgentEnvironmentRepository.environment_id == environment_id
                )
            )
        )

    @override
    async def memberships(self, environment_ids: list[uuid.UUID]) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """Read repository memberships for the entire environment list in one query."""
        rows = await self.db.execute(
            select(AgentEnvironmentRepository.environment_id, AgentEnvironmentRepository.repository_id)
            .where(AgentEnvironmentRepository.environment_id.in_(environment_ids))
            .order_by(AgentEnvironmentRepository.created_at, AgentEnvironmentRepository.id)
        )
        return [(environment_id, repository_id) for environment_id, repository_id in rows]
