"""Durable agent execution and Restate run orchestration."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, override
from uuid import NAMESPACE_URL, uuid5

import restate
import sentry_sdk
from ag_ui.core import (
    BaseEvent,
    MessagesSnapshotEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    UserMessage,
)
from pydantic import TypeAdapter
from pydantic_ai import AgentRunResult, AgentRunResultEvent, CancellationToken, RunCancelled, RunContext
from pydantic_ai.conversation import Conversation, ConversationTypeAdapter
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.exceptions import AgentRunError, UserError
from pydantic_ai.messages import AgentStreamEvent
from pydantic_ai.models import StreamedResponse
from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
from pydantic_ai.settings import ModelSettings
from pydantic_ai.ui.ag_ui import AGUIAdapter, AGUIEventStream
from pydantic_ai.usage import UsageLimits
from restate import RunOptions
from restate.ext.pydantic import RestateAgent

from app.agents.chat import AgentDeps, create_chat_agent, generate_conversation_title
from app.agents.providers import chat_model
from app.config import settings
from app.entities.activity import Activity, ActivityKind, ActivityTargetType
from app.schemas.agent_runs import AgentRunRequest

if TYPE_CHECKING:
    from collections.abc import AsyncIterable

    from pydantic_ai import Agent
    from pydantic_ai.models import Model

    from app.clients.activity import ActivityStore
    from app.clients.agent_conversations import PostgresConversationStore
    from app.clients.agent_credentials import AgentCredentialStore
    from app.clients.agent_streams import AgentEventStore
    from app.clients.agents import AgentConversationStore, AgentRunStore
    from app.clients.users import UserStore
    from app.entities.agents import AgentConversation, AgentRun
    from app.schemas.agents import ReasoningEffort
    from app.services.notifications import NotificationService

logger = logging.getLogger(__name__)
STEP_RETRIES = restate.RunOptions(max_attempts=3)


@dataclass(kw_only=True)
class StableAGUIEventStream(AGUIEventStream):
    """Deterministic IDs let a transformer reconstruct already delivered events."""

    message_sequence: int = 0
    namespace: str = ""

    @override
    def new_message_id(self) -> str:
        self.message_sequence += 1
        self.message_id = str(uuid5(NAMESPACE_URL, f"{self.namespace}:{self.message_sequence}"))
        return self.message_id


def failure_code(error: Exception) -> str:
    """Preserve the concrete failure category without exposing provider messages."""
    return type(error).__name__


def model_settings_for(model: Model, reasoning_effort: ReasoningEffort) -> ModelSettings:
    """Request readable reasoning summaries where the provider supports them."""
    if reasoning_effort == "none":
        return ModelSettings(thinking=False)
    if isinstance(model, OpenAIResponsesModel):
        return OpenAIResponsesModelSettings(thinking=reasoning_effort, openai_reasoning_summary="detailed")
    return ModelSettings(thinking=reasoning_effort, thinking_summary=True)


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


class AgentRunnerService:
    """Execute one authorized agent run and durably publish its lifecycle."""

    def __init__(
        self,
        *,
        conversations: AgentConversationStore,
        runs: AgentRunStore,
        conversation_store: PostgresConversationStore,
        credentials: AgentCredentialStore,
        activities: ActivityStore,
        notifications: NotificationService,
        users: UserStore,
    ) -> None:
        """Bind the authorization, persistence, credential, and notification stores."""
        self.conversations = conversations
        self.runs = runs
        self.conversation_store = conversation_store
        self.credentials = credentials
        self.activities = activities
        self.notifications = notifications
        self.users = users

    async def notify_terminal_run(
        self,
        streams: AgentEventStore,
        agent_run: AgentRun,
        conversation: AgentConversation,
        *,
        failed: bool,
    ) -> None:
        """Notify only when no browser is attached to the live run."""
        if await streams.watching(str(agent_run.id)):
            return
        user = await self.users.find(conversation.user_id)
        if user is None:
            return
        activity_id = uuid.uuid5(agent_run.id, "agent-notification")
        activity = Activity(
            id=activity_id,
            actor_id=user.id,
            repo_id=None,
            kind=ActivityKind.AGENT_RUN_FAILED if failed else ActivityKind.AGENT_RUN_COMPLETED,
            title=" ".join(agent_run.prompt.split())[:200] or conversation.title,
            target_type=ActivityTargetType.AGENT_CONVERSATION,
            target_id=conversation.id,
        )
        activity.actor = user
        if await self.activities.find(activity_id) is None:
            await self.activities.add(activity)
        await self.notifications.notify(activity)

    async def run(self, ctx: restate.Context, run_id: str, deps: AgentDeps) -> str:
        """Authorize at execution time and durably publish a terminal state."""
        agent_run = await self.runs.find(uuid.UUID(run_id))
        if agent_run is None:
            raise restate.TerminalError("Agent run unavailable")
        conversation_row = await self.conversations.get(agent_run.conversation_id)

        async def load_input() -> dict[str, str]:
            user = await self.users.get(conversation_row.user_id)
            if not user.is_active:
                raise restate.TerminalError("Chat access revoked")
            conversation = await self.conversation_store.load(str(conversation_row.id), scope=str(user.id))
            if conversation is None:
                conversation = Conversation(conversation_id=str(conversation_row.id))
            return {
                "status": agent_run.status,
                "prompt": agent_run.prompt,
                "model": agent_run.model,
                "reasoning_effort": agent_run.reasoning_effort,
                "user_id": str(user.id),
                "conversation": ConversationTypeAdapter.dump_json(conversation).decode(),
            }

        async def notify_completed_run() -> None:
            await self.notify_terminal_run(deps.streams, agent_run, conversation_row, failed=False)

        async def notify_failed_run() -> None:
            await self.notify_terminal_run(deps.streams, agent_run, conversation_row, failed=True)

        try:
            data = await ctx.run_typed("load authorized run", load_input, STEP_RETRIES)
            if data["status"] in {"completed", "failed", "cancelled"}:
                return run_id
            conversation = ConversationTypeAdapter.validate_json(data["conversation"])
            request = AgentRunRequest(
                run_id=run_id,
                conversation_id=str(conversation_row.id),
                user_id=uuid.UUID(data["user_id"]),
                prompt=data["prompt"],
                model=data["model"],
                reasoning_effort=data["reasoning_effort"],
            )
            async with chat_model(
                request.model,
                request.user_id,
                self.credentials,
                session_id=request.conversation_id,
            ) as model:
                if await deps.streams.cancelled(run_id):
                    raise RunCancelled("Run stopped")
                started = RunStartedEvent(thread_id=str(conversation_row.id), run_id=run_id)
                await ctx.run_typed(
                    "publish started run",
                    partial(deps.streams.append, run_id, "start", started.model_dump_json(by_alias=True)),
                    STEP_RETRIES,
                )
                await ctx.run_typed("mark running", partial(self.runs.start, agent_run), STEP_RETRIES)
                result = await self.run_chat_agent(
                    deps,
                    run_id=run_id,
                    conversation_id=str(conversation_row.id),
                    prompt=request.prompt,
                    model=model,
                    reasoning_effort=request.reasoning_effort,
                    conversation=conversation,
                    finish_stream=False,
                )

                async def save_conversation() -> None:
                    await persist_conversation(self.conversation_store, result, data["user_id"])

                await ctx.run_typed("save conversation", save_conversation, STEP_RETRIES)

                default_title = request.prompt[:200]

                async def save_generated_title() -> None:
                    await self.conversations.refresh(conversation_row)
                    if conversation_row.title != default_title:
                        return
                    title = await generate_conversation_title(model, request.prompt)
                    await self.conversations.update(conversation_row, {"title": title})

                try:
                    await ctx.run_typed("generate conversation title", save_generated_title, STEP_RETRIES)
                except restate.TerminalError as title_error:
                    logger.warning("Unable to generate conversation title %s: %s", run_id, title_error)
                await ctx.run_typed("save completed run", partial(self.runs.finish, agent_run), STEP_RETRIES)
                event = RunFinishedEvent(thread_id=str(conversation_row.id), run_id=run_id)
                await ctx.run_typed(
                    "publish completed run",
                    partial(deps.streams.append, run_id, "terminal", event.model_dump_json(by_alias=True)),
                    STEP_RETRIES,
                )
                try:
                    await ctx.run_typed("notify completed run", notify_completed_run, STEP_RETRIES)
                except restate.TerminalError as notify_error:
                    logger.warning("Unable to notify completed run %s: %s", run_id, notify_error)
                return run_id
        except (AgentRunError, UserError, restate.TerminalError) as error:
            logger.warning("Agent run %s failed (%s)", run_id, type(error).__name__)
            # Never expose provider responses or credential errors in notifications.
            code = failure_code(error)
            await ctx.run_typed("save failed run", partial(self.runs.fail, agent_run, code), STEP_RETRIES)
            failure = RunErrorEvent(message="Agent run failed", code=code)
            await ctx.run_typed(
                "publish failed run",
                partial(deps.streams.append, run_id, "terminal", failure.model_dump_json(by_alias=True)),
                STEP_RETRIES,
            )
            if not isinstance(error, RunCancelled):
                try:
                    await ctx.run_typed("notify failed run", notify_failed_run, STEP_RETRIES)
                except restate.TerminalError as notify_error:
                    logger.warning("Unable to notify failed run %s: %s", run_id, notify_error)
            return run_id

    @staticmethod
    async def run_chat_agent(
        deps: AgentDeps,
        *,
        run_id: str,
        conversation_id: str,
        prompt: str,
        model: Model,
        reasoning_effort: ReasoningEffort = "high",
        instructions: str = "",
        conversation: Conversation | None = None,
        finish_stream: bool = True,
    ) -> AgentRunResult:
        """Run the chat agent with durable, replayable AG-UI output."""
        return await AgentRunnerService.run_agent(
            create_chat_agent(model, instructions),
            deps,
            run_id=run_id,
            conversation_id=conversation_id,
            prompt=prompt,
            reasoning_effort=reasoning_effort,
            model_settings=model_settings_for(model, reasoning_effort),
            conversation=conversation,
            finish_stream=finish_stream,
        )

    @staticmethod
    async def run_agent[AgentDepsT: AgentDeps](
        agent: Agent[AgentDepsT, str],
        deps: AgentDepsT,
        *,
        run_id: str,
        conversation_id: str,
        prompt: str,
        reasoning_effort: ReasoningEffort = "high",
        model_settings: ModelSettings | None = None,
        conversation: Conversation | None = None,
        finish_stream: bool = True,
    ) -> AgentRunResult:
        """Journal model results, persist tokens before delivery, and recover interrupted streams.

        A callback is skipped when Restate replays a completed model step. If a model
        callback executes again, its previous request did not commit; a protocol
        snapshot replaces that partial response before the new attempt streams.
        """
        streams = deps.streams
        base_history = conversation.messages if conversation is not None else []

        async def publish(identity: str, event: BaseEvent) -> None:
            await streams.append(run_id, identity, event.model_dump_json(by_alias=True, exclude_none=True))

        run_input = AGUIAdapter.build_run_input(
            json.dumps(
                {"threadId": conversation_id, "runId": run_id, "messages": [], "tools": [], "context": [], "state": {}}
            ).encode()
        )
        adapter = AGUIAdapter(agent=agent, run_input=run_input)

        def transformer_for(namespace: str) -> StableAGUIEventStream:
            transformer = StableAGUIEventStream(run_input=adapter.run_input)
            transformer.namespace = namespace
            transformer.message_id = str(uuid5(NAMESPACE_URL, f"{namespace}:initial"))
            return transformer

        transformer = transformer_for(run_id)
        native_adapter = TypeAdapter(AgentStreamEvent)
        lock = asyncio.Lock()
        seen: set[str] = set()

        async def apply(record: dict) -> None:
            nonlocal transformer
            if record.get("reset"):
                transformer = transformer_for(record["id"])
                messages = AGUIAdapter.dump_messages(base_history)
                messages.append(UserMessage(id=str(uuid5(NAMESPACE_URL, f"{run_id}:user")), content=prompt))
                await publish(record["id"], MessagesSnapshotEvent(messages=messages))
                return
            seen.add(record["id"])
            native = native_adapter.validate_json(record["event"])
            index = 0
            async for event in transformer.handle_event(native):
                await publish(f"{record['id']}:{index}", event)
                index += 1

        async for event in transformer.before_stream():
            await publish("start", event)
        for raw in await streams.history(f"{run_id}:native"):
            await apply(json.loads(raw))

        async def events(ctx: RunContext[AgentDepsT], source: AsyncIterable[AgentStreamEvent]) -> None:
            step = ctx.run_step
            attempt = 0
            if isinstance(source, StreamedResponse):
                attempt = await streams.attempt(run_id, step)
                if attempt > 1:
                    reset = {"id": f"model:{step}:{attempt}:reset", "reset": True}
                    async with lock:
                        await streams.append(f"{run_id}:native", reset["id"], json.dumps(reset))
                        await apply(reset)
            index = 0
            async for native in source:
                call = (
                    getattr(getattr(native, "part", None), "tool_call_id", None)
                    or getattr(getattr(native, "result", None), "tool_call_id", None)
                    or ctx.tool_call_id
                    or "model"
                )
                identity = f"{step}:{attempt}:{call}:{type(native).__name__}:{index}"
                index += 1
                record = {"id": identity, "event": native_adapter.dump_json(native).decode()}
                async with lock:
                    if identity in seen:
                        continue
                    await streams.append(f"{run_id}:native", identity, json.dumps(record))
                    await apply(record)

        durable = RestateAgent(
            agent, event_stream_handler=events, auto_wrap_tools=True, run_options=RunOptions(max_attempts=3)
        )
        token = CancellationToken()
        watcher = asyncio.create_task(AgentRunnerService.watch_cancellation(streams, run_id, token))
        try:
            # RestateAgent bypasses Agent.run, so Sentry's Pydantic AI integration
            # captures model requests but not the enclosing agent invocation.
            with sentry_sdk.new_scope() as scope:
                scope.set_conversation_id(conversation_id)
                name = agent.name or "GitEdge Chat"
                with sentry_sdk.start_span(op="gen_ai.invoke_agent", name=f"invoke_agent {name}") as span:
                    span.set_data("gen_ai.operation.name", "invoke_agent")
                    span.set_data("gen_ai.agent.name", name)
                    result = await durable.run(
                        prompt,
                        run_id=run_id,
                        conversation=conversation,
                        model_settings=model_settings
                        or ModelSettings(
                            thinking=False if reasoning_effort == "none" else reasoning_effort,
                            thinking_summary=reasoning_effort != "none",
                        ),
                        usage_limits=UsageLimits(request_limit=settings.AGENTS_MAX_REQUESTS),
                        # Redis already journals/deduplicates events; the SDK's auto-wrap callback
                        # returns an unawaited coroutine in restate-sdk 1.5.2.
                        event_stream_handler=events,
                        deps=deps,
                        cancellation_token=token,
                    )
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        index = 0
        async for event in transformer.handle_event(AgentRunResultEvent(result=result)):
            await publish(f"result:{index}", event)
            index += 1
        async for event in transformer.after_stream():
            if finish_stream or event.type != "RUN_FINISHED":
                await publish(f"result:{index}", event)
                index += 1
        return result

    @staticmethod
    async def watch_cancellation(streams: AgentEventStore, run_id: str, token: CancellationToken) -> None:
        """Cancel the run when FastAPI stores a stop request in Redis.

        FastAPI owns the authenticated cancel endpoint and appends to the run's Redis
        cancellation stream. The Restate app blocks on that stream and mirrors the
        request into the SDK token, so cancellation reaches an in-flight model call
        without depending on the browser connection.
        """
        if await streams.wait_cancelled(run_id):
            token.cancel()
