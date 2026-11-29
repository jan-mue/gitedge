"""SQL stores for agent chat sessions, runs, and notifications."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.clients.database import SQLStore
from app.config import settings
from app.entities.agents import AgentRun, AgentSession
from app.entities.users import User
from app.exceptions import ConflictError

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession


class AgentStore(SQLStore[AgentSession]):
    """Keep queries and atomic run writes outside the service layer."""

    def __init__(self, db: AsyncSession) -> None:
        """Use the request or durable invocation's database session."""
        super().__init__(db, AgentSession)

    async def sessions(self, user_id: uuid.UUID) -> list[AgentSession]:
        """List owned conversations in recency order."""
        return list(
            await self.db.scalars(
                select(AgentSession)
                .where(AgentSession.user_id == user_id, AgentSession.archived.is_(False))
                .order_by(AgentSession.updated_at.desc())
            )
        )

    async def run(self, run_id: uuid.UUID) -> AgentRun | None:
        """Find a turn for authorized streaming and durable execution."""
        return await self.db.get(AgentRun, run_id)

    async def request(self, session_id: uuid.UUID, request_id: str) -> AgentRun | None:
        """Find an earlier idempotent submission."""
        return await self.db.scalar(
            select(AgentRun).where(AgentRun.session_id == session_id, AgentRun.request_id == request_id)
        )

    async def create_run(self, turn: AgentRun) -> AgentRun:
        """Atomically deduplicate concurrent submissions by conversation/request ID."""
        session = await self.get(turn.session_id)
        await self.db.execute(select(User.id).where(User.id == session.user_id).with_for_update())
        existing = await self.request(turn.session_id, turn.request_id)
        if existing is not None:
            await self.db.commit()
            return existing
        count = await self.db.scalar(
            select(func.count())
            .select_from(AgentRun)
            .join(AgentSession)
            .where(AgentSession.user_id == session.user_id, AgentRun.status.in_(["pending", "running"]))
        )
        if count is not None and count >= settings.AGENTS_MAX_ACTIVE_RUNS:
            await self.db.rollback()
            raise ConflictError("Too many active agent runs")
        await self.db.execute(
            insert(AgentRun)
            .values(
                id=turn.id,
                session_id=turn.session_id,
                request_id=turn.request_id,
                prompt=turn.prompt,
                model=turn.model,
                status="pending",
            )
            .on_conflict_do_nothing(index_elements=[AgentRun.session_id, AgentRun.request_id])
        )
        await self.db.commit()
        stored = await self.request(turn.session_id, turn.request_id)
        if stored is None:
            raise RuntimeError("Turn submission was not persisted")
        return stored

    async def save_run(self, run: AgentRun) -> None:
        """Commit a turn state transition."""
        self.db.add(run)
        await self.db.commit()

    async def start(self, run: AgentRun) -> None:
        """Transition to running only inside the journaled start callback."""
        if run.status in {"completed", "failed", "cancelled"}:
            return
        run.status = "running"
        await self.save_run(run)

    async def finish(self, run: AgentRun) -> None:
        """Commit the successful terminal state exactly once."""
        persisted = await self.db.scalar(select(AgentRun.status).where(AgentRun.id == run.id))
        if persisted == "completed":
            return
        run.status = "completed"
        run.finished_at = datetime.now(UTC)
        await self.db.commit()

    async def fail(self, run: AgentRun, message: str) -> None:
        """Persist terminal failure for workspace notifications."""
        run.status = "cancelled" if message == "AgentRunCancelledError" else "failed"
        run.error = message
        run.finished_at = datetime.now(UTC)
        await self.db.commit()

    async def notifications(self, user_id: uuid.UUID) -> list[AgentRun]:
        """Return completed and failed turns only to their session owner."""
        return list(
            await self.db.scalars(
                select(AgentRun)
                .join(AgentSession)
                .where(
                    AgentSession.user_id == user_id,
                    AgentRun.status.in_(["completed", "failed"]),
                    AgentRun.notification_read.is_(False),
                )
                .order_by(AgentRun.finished_at.desc())
                .limit(50)
            )
        )

    async def runs(self, session_id: uuid.UUID) -> list[AgentRun]:
        """Read turns in execution order for reconnect and notifications."""
        return list(
            await self.db.scalars(
                select(AgentRun).where(AgentRun.session_id == session_id).order_by(AgentRun.created_at)
            )
        )

    async def active_run(self, session_id: uuid.UUID) -> AgentRun | None:
        """Find work that should survive a browser refresh."""
        return await self.db.scalar(
            select(AgentRun)
            .where(AgentRun.session_id == session_id, AgentRun.status.in_(["pending", "running"]))
            .order_by(AgentRun.created_at)
            .limit(1)
        )

    async def mark_read(self, run: AgentRun) -> None:
        """Dismiss a terminal notification after ownership has been checked."""
        run.notification_read = True
        await self.db.commit()
