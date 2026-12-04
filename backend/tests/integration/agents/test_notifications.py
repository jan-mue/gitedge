"""Restate harness coverage for browser presence and agent notifications."""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING

import httpx2
import pytest
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.clients.agent_streams import AgentStreamStore
from app.config import settings
from app.entities.activity import Activity, ActivityKind
from app.entities.agents import AgentConversation, AgentCredential, AgentRun
from app.entities.notifications import Notification
from app.entities.users import User
from tests.integration.agents.containers import OLLAMA_MODEL

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from testcontainers.community.ollama import OllamaContainer


async def keep_watching(streams: AgentStreamStore, run_id: str, watcher_id: str) -> None:
    """Refresh presence like the SSE route does for an active browser stream."""
    while True:
        await streams.watch(run_id, watcher_id)
        await asyncio.sleep(5)


async def run_agent(ingress_url: str, run_id: uuid.UUID) -> str:
    """Invoke the durable agent through Restate ingress, as the production queue does."""
    async with httpx2.AsyncClient(timeout=300) as client:
        response = await client.post(f"{ingress_url}/GitEdgeAgentRuns/run", json=str(run_id))
        response.raise_for_status()
        result: str = response.json()
        return result


@pytest.mark.flaky(reruns=2)
async def test_restate_agent_only_notifies_background_runs(
    infrastructure: dict[str, str],
    agent_ollama: OllamaContainer,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "REDIS_URL", infrastructure["REDIS_URL"])
    conversation_id = uuid.uuid4()
    watched_run_id = uuid.uuid4()
    background_run_id = uuid.uuid4()

    async with session_factory() as db:
        user = await db.scalar(select(User).where(User.email == "admin@example.com"))
        assert user is not None
        credential = await db.scalar(select(AgentCredential).where(AgentCredential.user_id == user.id))
        if credential is None:
            db.add(
                AgentCredential(
                    user_id=user.id,
                    provider="ollama",
                    label="Test Ollama",
                    base_url=f"{agent_ollama.get_endpoint()}/v1",
                )
            )
        else:
            credential.base_url = f"{agent_ollama.get_endpoint()}/v1"
        db.add(AgentConversation(id=conversation_id, user_id=user.id, title="Presence"))
        db.add_all(
            [
                AgentRun(
                    id=run_id,
                    conversation_id=conversation_id,
                    request_id=str(uuid.uuid4()),
                    model=f"ollama:{OLLAMA_MODEL}",
                    reasoning_effort="low",
                    prompt="Reply with exactly: ready",
                    status="pending",
                )
                for run_id in (watched_run_id, background_run_id)
            ]
        )
        await db.commit()

    async with Redis.from_url(infrastructure["REDIS_URL"], decode_responses=True) as redis:
        streams = AgentStreamStore(redis)
        watched = str(watched_run_id)
        await streams.watch(watched, "browser")
        refresh = asyncio.create_task(keep_watching(streams, watched, "browser"))
        try:
            assert await run_agent(infrastructure["RESTATE_INGRESS_URL"], watched_run_id) == watched
        finally:
            refresh.cancel()
            await asyncio.gather(refresh, return_exceptions=True)
            await streams.unwatch(watched, "browser")
        assert await run_agent(infrastructure["RESTATE_INGRESS_URL"], background_run_id) == str(background_run_id)

    async with session_factory() as db:
        runs = {
            run.id: run for run in await db.scalars(select(AgentRun).where(AgentRun.conversation_id == conversation_id))
        }
        assert runs[watched_run_id].status == "completed"
        assert runs[background_run_id].status == "completed"
        notifications = list(
            await db.scalars(
                select(Notification)
                .join(Activity, Notification.activity_id == Activity.id)
                .where(Activity.target_id == conversation_id)
            )
        )
        assert len(notifications) == 1
        activity = await db.get(Activity, notifications[0].activity_id)
        assert activity is not None
        assert activity.id == uuid.uuid5(background_run_id, "agent-notification")
        assert activity.kind == ActivityKind.AGENT_RUN_COMPLETED
        assert notifications[0].category == "agent"
        assert notifications[0].is_read is False
        await db.execute(delete(Activity).where(Activity.target_id == conversation_id))
        await db.execute(delete(AgentConversation).where(AgentConversation.id == conversation_id))
        await db.execute(delete(AgentCredential).where(AgentCredential.label == "Test Ollama"))
        await db.commit()
