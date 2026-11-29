"""Restate endpoint for one durable chat run."""

import logging
import uuid
from functools import cache, partial
from typing import TYPE_CHECKING

import restate
from ag_ui.core import RunErrorEvent, RunFinishedEvent, RunStartedEvent
from pydantic_ai import AgentRunResult  # noqa: TC002 - Restate evaluates run_typed callback annotations
from pydantic_ai.conversation import Conversation, ConversationTypeAdapter
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.exceptions import UnexpectedModelBehavior, UsageLimitExceeded, UserError
from uncalled_for import FailedDependency, Provided

from app.agents.chat import run_chat_agent
from app.agents.dependencies import AgentRunResourcesDep, get_chat_model, get_run_deps, inject
from app.clients.agent_conversations import PostgresConversationStore  # noqa: TC001 - Restate evaluates annotations
from app.clients.agent_streams import AgentRunCancelledError
from app.config import settings
from app.schemas.agent_turns import AgentTurnRequest

if TYPE_CHECKING:
    from starlette.types import ASGIApp


logger = logging.getLogger(__name__)
agent_runs = restate.Service(
    "GitEdgeAgentRuns",
    invocation_retry_policy=restate.InvocationRetryPolicy(max_attempts=3, on_max_attempts="pause"),
)
STEP_RETRIES = restate.RunOptions(max_attempts=3)
AGENT_ERRORS = (
    UsageLimitExceeded,
    UserError,
    UnexpectedModelBehavior,
    restate.TerminalError,
    NameError,
    TypeError,
    ValueError,
)
ERROR_CODES = {error.__name__ for error in (*AGENT_ERRORS, AgentRunCancelledError)}


def failure_code(error: Exception) -> str:
    """Preserve known child failure categories without exposing provider error messages."""
    if isinstance(error, restate.TerminalError) and error.message in ERROR_CODES:
        return error.message
    return type(error).__name__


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
    store = resources.store
    turn = await store.run(uuid.UUID(run_id))
    if turn is None:
        raise restate.TerminalError("Agent run unavailable")
    session = await store.get(turn.session_id)
    streams = resources.streams

    async def load_input() -> dict:
        user = await resources.users.get(session.user_id)
        if not user.is_active:
            raise restate.TerminalError("Chat access revoked")
        conversation = await resources.conversations.load(str(session.id), scope=str(user.id))
        if conversation is None:
            conversation = Conversation(conversation_id=str(session.id))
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
            session_id=str(session.id),
            user_id=uuid.UUID(data["user_id"]),
            prompt=data["prompt"],
            model=data["model"],
        )
        async with get_run_deps(request) as deps, get_chat_model(request) as model:
            if await streams.cancelled(run_id):
                raise AgentRunCancelledError("Run stopped")
            started = RunStartedEvent(thread_id=str(session.id), run_id=run_id)
            await ctx.run_typed(
                "publish started turn",
                partial(streams.append, run_id, "start", started.model_dump_json(by_alias=True)),
                STEP_RETRIES,
            )
            await ctx.run_typed("mark running", partial(store.start, turn), STEP_RETRIES)
            result = await run_chat_agent(
                deps,
                run_id=run_id,
                session_id=str(session.id),
                prompt=request.prompt,
                model=model,
                conversation=conversation,
                finish_stream=False,
            )
            await ctx.run_typed(
                "save conversation",
                partial(persist_conversation, resources.conversations, result, data["user_id"]),
                STEP_RETRIES,
            )
            await ctx.run_typed("save completed run", partial(store.finish, turn), STEP_RETRIES)
            event = RunFinishedEvent(thread_id=str(session.id), run_id=run_id)
            await ctx.run_typed(
                "publish completed turn",
                partial(streams.append, run_id, "terminal", event.model_dump_json(by_alias=True)),
                STEP_RETRIES,
            )
            return run_id
    except AGENT_ERRORS as error:
        logger.warning("Agent run %s failed (%s)", run_id, type(error).__name__)
        # Never expose provider responses or credential errors in notifications.
        code = failure_code(error)
        await ctx.run_typed("save failed run", partial(store.fail, turn, code), STEP_RETRIES)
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
