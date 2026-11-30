"""Authenticated chat API; durable execution lives behind the Restate endpoint."""

import uuid
from typing import Annotated

from ag_ui.core import Message
from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse
from pydantic_ai.ui.ag_ui import AGUIAdapter

from app.agents.providers import available_models
from app.api.dependencies import AgentServiceDep, AgentStreamsStoreDep, CurrentUser
from app.schemas.agents import (
    ConversationCreate,
    ConversationPublic,
    ConversationUpdate,
    RunCreate,
    RunPublic,
)

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("/models")
async def models(_user: CurrentUser) -> list[str]:
    """List the models currently served by Ollama."""
    return await available_models()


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
    """Accept a durable turn without tying execution to this request."""
    return RunPublic.model_validate(await agents.submit(conversation_id, body, user))


@router.get("/runs/{run_id}")
async def status(run_id: uuid.UUID, user: CurrentUser, agents: AgentServiceDep) -> RunPublic:
    """Get an authorized turn status."""
    return RunPublic.model_validate(await agents.get_run(run_id, user))


@router.get("/runs/{run_id}/events")
async def events(
    run_id: uuid.UUID,
    user: CurrentUser,
    agents: AgentServiceDep,
    streams: AgentStreamsStoreDep,
    last_event_id: Annotated[str, Header()] = "0-0",
) -> StreamingResponse:
    """Replay stored AG-UI protocol events from Last-Event-ID."""
    await status(run_id, user, agents)
    return StreamingResponse(
        streams.read(str(run_id), last_event_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/notifications")
async def notifications(user: CurrentUser, agents: AgentServiceDep) -> list[RunPublic]:
    """Notify the owner when a chat run finishes or fails."""
    return [RunPublic.model_validate(item) for item in await agents.runs.notifications(user.id)]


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


@router.post("/runs/{run_id}/read", status_code=204)
async def read_notification(run_id: uuid.UUID, user: CurrentUser, agents: AgentServiceDep) -> None:
    """Dismiss a completed or failed run notification."""
    turn = await agents.get_run(run_id, user)
    await agents.runs.update(turn, {"notification_read": True})


@router.post("/runs/{run_id}/cancel", status_code=202)
async def cancel_run(
    run_id: uuid.UUID, user: CurrentUser, agents: AgentServiceDep, streams: AgentStreamsStoreDep
) -> RunPublic:
    """Request a durable stop without tying cancellation to a browser connection."""
    turn = await agents.get_run(run_id, user)
    if turn.status in {"pending", "running"}:
        await streams.cancel(str(run_id))
    return RunPublic.model_validate(turn)
