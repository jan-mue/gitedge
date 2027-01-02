"""Authenticated chat API; durable execution lives behind the Restate endpoint."""

import time
import uuid
from typing import TYPE_CHECKING, Annotated

from ag_ui.core import Message, RunErrorEvent
from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse
from pydantic_ai.ui.ag_ui import AGUIAdapter

from app.agents.catalog import agent_providers
from app.api.dependencies import AgentServiceDep, AgentStreamsStoreDep, CurrentUser
from app.schemas.agents import (
    ConversationCreate,
    ConversationPublic,
    ConversationUpdate,
    CredentialCreate,
    CredentialPublic,
    EnvironmentCreate,
    EnvironmentPublic,
    EnvironmentUpdate,
    ProviderPublic,
    RunCreate,
    RunPublic,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

router = APIRouter(prefix="/agents", tags=["agents"])
_WATCH_REFRESH_SECONDS = 5


@router.get("/models")
async def models(user: CurrentUser, agents: AgentServiceDep) -> list[str]:
    """List models available through the user's configured connections."""
    return await agents.models(user)


@router.get("/providers")
async def providers(_user: CurrentUser) -> list[ProviderPublic]:
    """List configurable providers without secret material."""
    return [
        ProviderPublic(
            provider=provider,
            label=spec.label,
            editable=spec.editable,
            secret_required=spec.secret_required,
        )
        for provider, spec in agent_providers().items()
    ]


@router.get("/credentials")
async def credentials(user: CurrentUser, agents: AgentServiceDep) -> list[CredentialPublic]:
    """List provider connection metadata."""
    return await agents.provider_connections(user)


@router.put("/credentials/{provider}")
async def save_credentials(
    provider: str, body: CredentialCreate, user: CurrentUser, agents: AgentServiceDep
) -> CredentialPublic:
    """Replace a provider key or endpoint; secrets cannot be read back."""
    return await agents.save_connection(provider, body, user)


@router.delete("/credentials/{provider}", status_code=204)
async def remove_credentials(provider: str, user: CurrentUser, agents: AgentServiceDep) -> None:
    """Revoke this account's provider connection."""
    await agents.remove_connection(provider, user)


@router.get("/conversations")
async def conversations(user: CurrentUser, agents: AgentServiceDep) -> list[ConversationPublic]:
    """List private conversations."""
    return await agents.list_conversations(user)


@router.post("/conversations", status_code=201)
async def create_conversation(
    body: ConversationCreate, user: CurrentUser, agents: AgentServiceDep
) -> ConversationPublic:
    """Start a new private chat conversation."""
    return ConversationPublic.model_validate(await agents.create_conversation(body, user))


@router.post("/conversations/{conversation_id}/runs", status_code=202)
async def submit(conversation_id: uuid.UUID, body: RunCreate, user: CurrentUser, agents: AgentServiceDep) -> RunPublic:
    """Accept a durable run without tying execution to this request."""
    return RunPublic.model_validate(await agents.submit(conversation_id, body, user))


@router.get("/runs/{run_id}")
async def status(run_id: uuid.UUID, user: CurrentUser, agents: AgentServiceDep) -> RunPublic:
    """Get an authorized run status."""
    return RunPublic.model_validate(await agents.get_run(run_id, user))


@router.get("/runs/{run_id}/events")
async def events(
    run_id: uuid.UUID,
    user: CurrentUser,
    agents: AgentServiceDep,
    streams: AgentStreamsStoreDep,
    last_event_id: Annotated[str, Header(pattern=r"^[0-9]{1,20}-[0-9]{1,20}$")] = "0-0",
) -> StreamingResponse:
    """Replay stored AG-UI protocol events from Last-Event-ID."""
    await status(run_id, user, agents)
    run = str(run_id)

    async def stream() -> AsyncIterator[str]:
        watcher_id = str(uuid.uuid4())
        await streams.watch(run, watcher_id)
        refreshed = time.monotonic()
        try:
            async for chunk in streams.read(run, last_event_id):
                now = time.monotonic()
                if now - refreshed >= _WATCH_REFRESH_SECONDS:
                    await streams.watch(run, watcher_id)
                    refreshed = now
                yield chunk
        finally:
            await streams.unwatch(run, watcher_id)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations/{conversation_id}/messages")
async def messages(conversation_id: uuid.UUID, user: CurrentUser, agents: AgentServiceDep) -> list[Message]:
    """Read persisted conversation history in the same AG-UI format as live events."""
    return AGUIAdapter.dump_messages(await agents.messages(conversation_id, user))


@router.patch("/conversations/{conversation_id}")
async def update_conversation(
    conversation_id: uuid.UUID, body: ConversationUpdate, user: CurrentUser, agents: AgentServiceDep
) -> ConversationPublic:
    """Persist chat names, pinning, and archiving."""
    return await agents.update_conversation(conversation_id, body, user)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: uuid.UUID, user: CurrentUser, agents: AgentServiceDep) -> None:
    """Permanently delete an idle owned conversation and its messages."""
    await agents.delete_conversation(conversation_id, user)


@router.get("/conversations/{conversation_id}/runs")
async def runs(conversation_id: uuid.UUID, user: CurrentUser, agents: AgentServiceDep) -> list[RunPublic]:
    """Find durable invocations for reattachment after a refresh."""
    await agents.conversation(conversation_id, user)
    return [RunPublic.model_validate(item) for item in await agents.runs.runs(conversation_id)]


@router.post("/runs/{run_id}/cancel", status_code=202)
async def cancel_run(
    run_id: uuid.UUID, user: CurrentUser, agents: AgentServiceDep, streams: AgentStreamsStoreDep
) -> RunPublic:
    """Request a durable stop without tying cancellation to a browser connection."""
    agent_run = await agents.get_run(run_id, user)
    if agent_run.status in {"pending", "running"}:
        was_pending = agent_run.status == "pending"
        agent_run = await agents.cancel_pending_run(agent_run)
        await streams.cancel(str(run_id))
        if was_pending:
            failure = RunErrorEvent(message="Agent run cancelled", code="RunCancelled")
            await streams.append(str(run_id), "terminal", failure.model_dump_json(by_alias=True))
    return RunPublic.model_validate(agent_run)


@router.get("/environments")
async def environments(user: CurrentUser, agents: AgentServiceDep) -> list[EnvironmentPublic]:
    """List private repository collections used by setup and coding chats."""
    return await agents.list_environments(user)


@router.post("/environments", status_code=201)
async def create_environment(body: EnvironmentCreate, user: CurrentUser, agents: AgentServiceDep) -> EnvironmentPublic:
    """Create a repository environment for a setup chat."""
    return EnvironmentPublic.model_validate(await agents.create_environment(body, user))


@router.put("/environments/{environment_id}")
async def update_environment(
    environment_id: uuid.UUID, body: EnvironmentUpdate, user: CurrentUser, agents: AgentServiceDep
) -> EnvironmentPublic:
    """Edit a setup script and instructions for the next setup run."""
    return await agents.update_environment(environment_id, body, user)
