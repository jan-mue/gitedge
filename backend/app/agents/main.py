"""Restate endpoint for one durable chat run."""

import logging
import uuid
from functools import cache, partial
from typing import TYPE_CHECKING

import restate
from ag_ui.core import RunErrorEvent, RunFinishedEvent, RunStartedEvent
from pydantic_ai import AgentRunResult, RunCancelled
from pydantic_ai.conversation import Conversation, ConversationTypeAdapter
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.exceptions import AgentRunError, UserError
from uncalled_for import FailedDependency, Provided

from app.agents.chat import run_chat_agent
from app.agents.dependencies import AgentRunResourcesDep, get_chat_model, get_run_deps, inject
from app.clients.activity import ActivityStore  # noqa: TC001 - Restate evaluates annotations
from app.clients.agent_conversations import PostgresConversationStore  # noqa: TC001 - Restate evaluates annotations
from app.clients.agent_streams import AgentEventStore  # noqa: TC001 - Restate evaluates annotations
from app.clients.users import UserStore  # noqa: TC001 - Restate evaluates annotations
from app.config import settings
from app.entities.activity import Activity, ActivityKind, ActivityTargetType
from app.entities.agents import AgentConversation, AgentRun  # noqa: TC001 - Restate evaluates annotations
from app.schemas.agent_turns import AgentTurnRequest
from app.services.notifications import NotificationService  # noqa: TC001 - Restate evaluates annotations

if TYPE_CHECKING:
    from starlette.types import ASGIApp


logger = logging.getLogger(__name__)
agent_runs = restate.Service(
    "GitEdgeAgentRuns",
    invocation_retry_policy=restate.InvocationRetryPolicy(max_attempts=3, on_max_attempts="pause"),
)
STEP_RETRIES = restate.RunOptions(max_attempts=3)


def failure_code(error: Exception) -> str:
    """Preserve the concrete failure category without exposing provider messages."""
    return type(error).__name__


async def notify_terminal_run(
    activities: ActivityStore,
    notifications: NotificationService,
    streams: AgentEventStore,
    users: UserStore,
    turn: AgentRun,
    conversation: AgentConversation,
    *,
    failed: bool,
) -> None:
    """Notify only when no browser is attached to the live run."""
    if await streams.watching(str(turn.id)):
        return
    user = await users.find(conversation.user_id)
    if user is None:
        return
    activity_id = uuid.uuid5(turn.id, "agent-notification")
    activity = Activity(
        id=activity_id,
        actor_id=user.id,
        repo_id=None,
        kind=ActivityKind.AGENT_RUN_FAILED if failed else ActivityKind.AGENT_RUN_COMPLETED,
        title=" ".join(turn.prompt.split())[:200] or conversation.title,
        target_type=ActivityTargetType.AGENT_CONVERSATION,
        target_id=conversation.id,
    )
    activity.actor = user
    if await activities.find(activity_id) is None:
        await activities.add(activity)
    await notifications.notify(activity)


async def persist_conversation(
    conversations: PostgresConversationStore,
    result: AgentRunResult,
    scope: str,
) -> None:
    """Store a completed run, treating an already-committed identical save as success."""
    try:
        await conversations.save(result, scope=scope)
    except ConversationConflict:
        stored = await conversations.load(result.conversation.conversation_id, scope=scope)
        if stored is None or stored.messages != result.conversation.messages:
            raise


@agent_runs.handler()
@inject
async def run(ctx: restate.Context, run_id: str, resources: AgentRunResourcesDep = Provided) -> str:
    """Authorize at execution time and durably publish a terminal state."""
    if isinstance(resources, FailedDependency):
        raise resources.error
    turn = await resources.runs.find(uuid.UUID(run_id))
    if turn is None:
        raise restate.TerminalError("Agent run unavailable")
    conversation_row = await resources.conversations.get(turn.conversation_id)
    streams = resources.streams

    async def load_input() -> dict:
        user = await resources.users.get(conversation_row.user_id)
        if not user.is_active:
            raise restate.TerminalError("Chat access revoked")
        conversation = await resources.conversation_store.load(str(conversation_row.id), scope=str(user.id))
        if conversation is None:
            conversation = Conversation(conversation_id=str(conversation_row.id))
        return {
            "status": turn.status,
            "prompt": turn.prompt,
            "model": turn.model,
            "user_id": str(user.id),
            "conversation": ConversationTypeAdapter.dump_json(conversation).decode(),
        }

    try:
        data = await ctx.run_typed("load authorized run", load_input, STEP_RETRIES)
        if data["status"] in {"completed", "failed", "cancelled"}:
            return run_id
        conversation = ConversationTypeAdapter.validate_json(data["conversation"])
        request = AgentTurnRequest(
            run_id=run_id,
            conversation_id=str(conversation_row.id),
            user_id=uuid.UUID(data["user_id"]),
            prompt=data["prompt"],
            model=data["model"],
        )
        async with get_run_deps(request) as deps, get_chat_model(request) as model:
            if await streams.cancelled(run_id):
                raise RunCancelled("Run stopped")
            started = RunStartedEvent(thread_id=str(conversation_row.id), run_id=run_id)
            await ctx.run_typed(
                "publish started turn",
                partial(streams.append, run_id, "start", started.model_dump_json(by_alias=True)),
                STEP_RETRIES,
            )
            await ctx.run_typed("mark running", partial(resources.runs.start, turn), STEP_RETRIES)
            result = await run_chat_agent(
                deps,
                run_id=run_id,
                conversation_id=str(conversation_row.id),
                prompt=request.prompt,
                model=model,
                conversation=conversation,
                finish_stream=False,
            )
            await ctx.run_typed(
                "save conversation",
                partial(persist_conversation, resources.conversation_store, result, data["user_id"]),
                STEP_RETRIES,
            )
            await ctx.run_typed("save completed run", partial(resources.runs.finish, turn), STEP_RETRIES)
            await ctx.run_typed(
                "notify completed run",
                partial(
                    notify_terminal_run,
                    resources.activities,
                    resources.notifications,
                    resources.streams,
                    resources.users,
                    turn,
                    conversation_row,
                    failed=False,
                ),
                STEP_RETRIES,
            )
            event = RunFinishedEvent(thread_id=str(conversation_row.id), run_id=run_id)
            await ctx.run_typed(
                "publish completed turn",
                partial(streams.append, run_id, "terminal", event.model_dump_json(by_alias=True)),
                STEP_RETRIES,
            )
            return run_id
    except (AgentRunError, UserError, restate.TerminalError) as error:
        logger.warning("Agent run %s failed (%s)", run_id, type(error).__name__)
        # Never expose provider responses or credential errors in notifications.
        code = failure_code(error)
        await ctx.run_typed("save failed run", partial(resources.runs.fail, turn, code), STEP_RETRIES)
        await ctx.run_typed(
            "notify failed run",
            partial(
                notify_terminal_run,
                resources.activities,
                resources.notifications,
                resources.streams,
                resources.users,
                turn,
                conversation_row,
                failed=True,
            ),
            STEP_RETRIES,
        )
        failure = RunErrorEvent(message="Agent run failed", code=code)
        await ctx.run_typed(
            "publish failed run",
            partial(streams.append, run_id, "terminal", failure.model_dump_json(by_alias=True)),
            STEP_RETRIES,
        )
        return run_id


@cache
def restate_app() -> ASGIApp:
    """Expose a signed request-response ASGI endpoint compatible with Vercel Functions."""
    keys = [settings.RESTATE_IDENTITY_PUBLIC_KEY] if settings.RESTATE_IDENTITY_PUBLIC_KEY else []
    if settings.VERCEL_ENV != "development" and not keys:
        raise RuntimeError("Restate endpoint identity verification is required")
    return restate.app(services=[agent_runs], protocol="request_response", identity_keys=keys)
