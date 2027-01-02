"""Durable agent execution and Restate run orchestration."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path  # noqa: TC003 - Restate evaluates run_typed callback annotations
from typing import TYPE_CHECKING, override
from uuid import NAMESPACE_URL, uuid5

import restate
import sentry_sdk
from ag_ui.core import (
    BaseEvent,
    CustomEvent,
    MessagesSnapshotEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    UserMessage,
)
from anyio import Path as AsyncPath
from pydantic import TypeAdapter
from pydantic_ai import Agent, AgentRunResult, AgentRunResultEvent, CancellationToken, RunCancelled, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.conversation import Conversation, ConversationTypeAdapter
from pydantic_ai.conversation_store import ConversationConflict, ConversationStore
from pydantic_ai.exceptions import UnexpectedModelBehavior, UsageLimitExceeded, UserError
from pydantic_ai.messages import AgentStreamEvent
from pydantic_ai.models import Model, StreamedResponse
from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
from pydantic_ai.settings import ModelSettings
from pydantic_ai.ui.ag_ui import AGUIAdapter, AGUIEventStream
from pydantic_ai.usage import UsageLimits
from pydantic_ai.workspaces import CommandResult, Workspace, WorkspaceBackend, WorkspaceError, WorkspaceRef
from pydantic_ai_harness.docker_container import DockerContainer, DockerContainerBackend
from pydantic_ai_harness.shell import CommandOutputEvent
from restate import RunOptions
from restate.ext.pydantic import RestateAgent

from app.agents.titles import generate_conversation_title
from app.clients.agent_repositories import configure_git, prepare_environment, run_setup_script
from app.config import settings
from app.entities.activity import Activity, ActivityKind, ActivityTargetType
from app.exceptions import ApplicationError
from app.sandboxes.vercel import VercelSandbox, VercelSandboxBackend
from app.schemas.agent_runs import AgentRunRequest

if TYPE_CHECKING:
    from collections.abc import AsyncIterable, AsyncIterator

    from pydantic_ai.messages import CapabilityEvent

    from app.agents.coding import CodingAgentDeps
    from app.agents.setup import SetupAgentDeps
    from app.clients.activity import ActivityStore
    from app.clients.agent_streams import AgentEventStore
    from app.clients.agents import AgentConversationStore, AgentEnvironmentStore, AgentRunStore
    from app.clients.repositories import RepositoryStore
    from app.clients.users import UserStore
    from app.entities.agents import AgentConversation, AgentRun
    from app.schemas.agents import ReasoningEffort
    from app.services.authorization import AuthorizationService
    from app.services.notifications import NotificationService

type AgentDeps = CodingAgentDeps | SetupAgentDeps
type Sandbox = AbstractCapability[AgentDeps]


@dataclass(frozen=True)
class AgentBinding[Deps]:
    """Keep an agent paired with the dependencies it accepts."""

    agent: Agent[Deps, str]
    deps: Deps
    model: Model

    async def run(
        self,
        runner: AgentRunnerService,
        request: AgentRunRequest,
        conversation: Conversation,
        workspace: WorkspaceBackend,
    ) -> AgentRunResult:
        """Run this agent inside the workspace managed by the caller."""
        return await runner.run_agent(
            self.agent,
            self.deps,
            run_id=request.run_id,
            conversation_id=request.conversation_id,
            prompt=request.prompt,
            model_settings=model_settings_for(self.model, request.reasoning_effort),
            conversation=conversation,
            finish_stream=False,
            workspace=workspace,
        )


type AgentSession = AgentBinding[CodingAgentDeps] | AgentBinding[SetupAgentDeps]
type AgentFactory = Callable[[AgentRunRequest], AbstractAsyncContextManager[AgentSession]]

logger = logging.getLogger(__name__)
STEP_RETRIES = restate.RunOptions(max_attempts=3)
CLEANUP_RETRIES = restate.RunOptions(max_attempts=1)
WORKSPACE_AGENT_ERRORS = (
    UsageLimitExceeded,
    UserError,
    UnexpectedModelBehavior,
    WorkspaceError,
    restate.TerminalError,
    NameError,
    TypeError,
    ValueError,
    RunCancelled,
)
WORKSPACE_ERROR_CODES = {error.__name__ for error in WORKSPACE_AGENT_ERRORS}


@dataclass(kw_only=True)
class StableAGUIEventStream(AGUIEventStream):
    """Deterministic IDs let a transformer reconstruct already delivered events."""

    message_sequence: int = 0
    namespace: str = ""
    command_sequences: dict[str, int] = field(default_factory=dict)

    @override
    def new_message_id(self) -> str:
        self.message_sequence += 1
        self.message_id = str(uuid5(NAMESPACE_URL, f"{self.namespace}:{self.message_sequence}"))
        return self.message_id

    @override
    async def handle_capability_event(self, event: CapabilityEvent) -> AsyncIterator[BaseEvent]:
        """Expose upstream shell output as a custom AG-UI event for the workspace UI."""
        if isinstance(event, CommandOutputEvent) and event.tool_call_id is not None:
            command_id = event.tool_call_id
            sequence = self.command_sequences.get(command_id, 0)
            self.command_sequences[command_id] = sequence + 1
            yield CustomEvent(
                name="bash_output",
                value={"command_id": command_id, "stream": "combined", "chunk": event.text, "sequence": sequence},
            )
        else:
            async for output in super().handle_capability_event(event):
                yield output


def failure_code(error: Exception) -> str:
    """Preserve the concrete failure category without exposing provider messages."""
    if isinstance(error, restate.TerminalError) and error.message in WORKSPACE_ERROR_CODES:
        return error.message
    if isinstance(error, WorkspaceError):
        return "WorkspaceError"
    return type(error).__name__


def model_settings_for(model: Model, reasoning_effort: ReasoningEffort) -> ModelSettings:
    """Request readable reasoning summaries where the provider supports them."""
    if reasoning_effort == "none":
        return ModelSettings(thinking=False)
    if isinstance(model, OpenAIResponsesModel):
        return OpenAIResponsesModelSettings(thinking=reasoning_effort, openai_reasoning_summary="detailed")
    return ModelSettings(thinking=reasoning_effort, thinking_summary=True)


async def persist_conversation(
    conversations: ConversationStore,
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
        conversation_store: ConversationStore,
        environments: AgentEnvironmentStore,
        users: UserStore,
        repositories: RepositoryStore,
        authorization: AuthorizationService,
        activities: ActivityStore,
        notifications: NotificationService,
        streams: AgentEventStore,
        sandbox: Sandbox,
        agent_factory: AgentFactory,
    ) -> None:
        """Bind the persistence, authorization, event stream, sandbox, and notification dependencies."""
        self.conversations = conversations
        self.runs = runs
        self.conversation_store = conversation_store
        self.environments = environments
        self.users = users
        self.repositories = repositories
        self.authorization = authorization
        self.activities = activities
        self.notifications = notifications
        self.streams = streams
        self.sandbox = sandbox
        self.agent_factory = agent_factory

    async def notify_terminal_run(
        self,
        agent_run: AgentRun,
        conversation: AgentConversation,
        *,
        failed: bool,
    ) -> None:
        """Notify only when no browser is attached to the live run."""
        if await self.streams.watching(str(agent_run.id)):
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

    async def run(
        self,
        ctx: restate.Context,
        run_id: str,
    ) -> str:
        """Authorize and execute one setup or coding workspace run."""
        agent_run = await self.runs.find(uuid.UUID(run_id))
        if agent_run is None:
            raise restate.TerminalError("Agent run unavailable")
        conversation_row = await self.conversations.get(agent_run.conversation_id)

        async def load_input() -> dict:
            user = await self.users.get(conversation_row.user_id)
            if conversation_row.environment_id is None:
                raise restate.TerminalError("Environment unavailable")
            environment = await self.environments.find(conversation_row.environment_id)
            if not user.is_active or environment is None or environment.user_id != user.id:
                raise restate.TerminalError("Environment access revoked")
            members = await self.environments.repositories(environment.id)
            try:
                for member in members:
                    await self.authorization.require(await self.repositories.get(member), user)
            except ApplicationError as error:
                raise restate.TerminalError("Repository access revoked") from error
            conversation = await self.conversation_store.load(str(conversation_row.id), scope=str(user.id))
            if conversation is None:
                conversation = Conversation(conversation_id=str(conversation_row.id))
            return {
                "status": agent_run.status,
                "prompt": agent_run.prompt,
                "model": agent_run.model,
                "reasoning_effort": agent_run.reasoning_effort,
                "user_id": str(user.id),
                "author_name": user.display_name or user.name,
                "author_email": str(user.email),
                "snapshot": conversation_row.snapshot_id or environment.snapshot_id,
                "setup": conversation_row.kind == "setup" and not conversation.messages,
                "script": environment.setup_script,
                "instructions": environment.instructions,
                "conversation": ConversationTypeAdapter.dump_json(conversation).decode(),
                "repositories": [str(item) for item in members],
            }

        try:
            data = await ctx.run_typed("load authorized run", load_input, STEP_RETRIES)
        except restate.TerminalError as error:
            await self._record_failure(ctx, agent_run, failure_code(error))
            return run_id
        if data["status"] in {"completed", "failed", "cancelled"}:
            return run_id
        conversation = ConversationTypeAdapter.validate_json(data["conversation"])
        members = [uuid.UUID(item) for item in data["repositories"]]
        request = AgentRunRequest(
            run_id=run_id,
            conversation_id=str(conversation_row.id),
            user_id=uuid.UUID(data["user_id"]),
            prompt=data["prompt"],
            model=data["model"],
            reasoning_effort=data["reasoning_effort"],
            instructions=data["instructions"],
            repository_ids=members,
            coding=conversation_row.kind == "coding",
        )
        return await self.run_workspace(
            ctx,
            run_id,
            agent_run=agent_run,
            conversation_row=conversation_row,
            request=request,
            conversation=conversation,
            snapshot=data["snapshot"],
            setup=data["setup"],
            script=data["script"],
            author_name=data["author_name"],
            author_email=data["author_email"],
        )

    async def _record_failure(self, ctx: restate.Context, agent_run: AgentRun, code: str) -> None:
        """End both the database run and the browser stream, including preflight failures."""
        run_id = str(agent_run.id)
        await ctx.run_typed("save failed run", partial(self.runs.fail, agent_run, code), STEP_RETRIES)
        message = "Agent run cancelled" if code == "RunCancelled" else "Agent run failed"
        failure = RunErrorEvent(message=message, code=code)
        await ctx.run_typed(
            "publish failed run",
            partial(self.streams.append, run_id, "terminal", failure.model_dump_json(by_alias=True)),
            STEP_RETRIES,
        )

    async def run_workspace(
        self,
        ctx: restate.Context,
        run_id: str,
        *,
        agent_run: AgentRun,
        conversation_row: AgentConversation,
        request: AgentRunRequest,
        conversation: Conversation,
        snapshot: str | None,
        setup: bool,
        script: str,
        author_name: str,
        author_email: str,
    ) -> str:
        """Prepare a sandbox, execute setup/coding, and durably publish its lifecycle."""
        machine: WorkspaceBackend | None = None
        members = request.repository_ids
        instructions = request.instructions

        try:
            if await ctx.run_typed("check cancellation", partial(self.streams.cancelled, run_id), STEP_RETRIES):
                raise RunCancelled("Run stopped")
            started = RunStartedEvent(thread_id=str(conversation_row.id), run_id=run_id)
            await ctx.run_typed(
                "publish started run",
                partial(self.streams.append, run_id, "start", started.model_dump_json(by_alias=True)),
                STEP_RETRIES,
            )
            await ctx.run_typed("mark running", partial(self.runs.start, agent_run), STEP_RETRIES)

            async def prepare_workspace() -> dict[str, str]:
                nonlocal machine
                machine = await self.workspace_backend(self.sandbox, f"gitedge-{run_id}", snapshot)
                await machine.working_dir()
                ref = machine.ref
                if ref is None:
                    raise RuntimeError("Sandbox did not report its workspace ref")
                return {"provider": ref.provider, "id": ref.id}

            saved_ref = await ctx.run_typed("prepare workspace", prepare_workspace, STEP_RETRIES)
            if machine is None:
                machine = await self.workspace_backend(self.sandbox, f"gitedge-{run_id}", ref=WorkspaceRef(**saved_ref))
            setup_results: list[dict[str, str | int]] = []
            if setup:

                async def setup_command(workspace: Workspace, root: str) -> CommandResult:
                    command_task = asyncio.create_task(run_setup_script(workspace, root))
                    stop_task = asyncio.create_task(self.streams.wait_cancelled(run_id))
                    try:
                        done, _ = await asyncio.wait({command_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
                        if stop_task in done and stop_task.result():
                            raise restate.TerminalError("RunCancelled")
                        result = await command_task
                    finally:
                        command_task.cancel()
                        stop_task.cancel()
                        await asyncio.gather(command_task, stop_task, return_exceptions=True)
                    command_id = str(uuid.uuid5(NAMESPACE_URL, f"setup:{run_id}:{root}"))
                    for stream, chunk in (("stdout", result.stdout), ("stderr", result.stderr)):
                        if chunk:
                            event = CustomEvent(
                                name="bash_output",
                                value={"command_id": command_id, "stream": stream, "chunk": chunk, "sequence": 0},
                            )
                            await self.streams.append(
                                run_id, f"setup:{command_id}:{stream}:0", event.model_dump_json(by_alias=True)
                            )
                    return result

                setup_results = await ctx.run_typed(
                    "prepare repositories",
                    partial(
                        prepare_environment,
                        machine,
                        self.repositories,
                        request.user_id,
                        members,
                        script,
                        instructions,
                        execute=setup_command,
                    ),
                    STEP_RETRIES,
                )
            await ctx.run_typed(
                "configure Git", partial(configure_git, machine, members, author_name, author_email), STEP_RETRIES
            )
            final_instructions = instructions + (
                "\nThis is a setup run. The saved setup scripts have already run. "
                "If the results satisfy the requested setup, report readiness without further tools or edits. "
                "Otherwise repair failed commands or missing requirements and save reproducible setup.sh and "
                "instructions.md in each repository's .gitedge/agents directory. Setup results: "
                + json.dumps(setup_results)
                if setup
                else ""
            )
            final_instructions += (
                "\nRepository paths: "
                + ", ".join(f"/workspace/{member}" for member in members)
                + ". Before changing a repository, read its AGENTS.md and .gitedge/agents/instructions.md."
            )
            agent_request = request.model_copy(update={"instructions": final_instructions})

            async with self.agent_factory(agent_request) as session:
                result = await session.run(self, agent_request, conversation, machine)
                checkpoint = await ctx.run_typed(
                    "snapshot sandbox", partial(self.snapshot_workspace, machine), STEP_RETRIES
                )
                await ctx.run_typed(
                    "save conversation",
                    partial(persist_conversation, self.conversation_store, result, str(conversation_row.user_id)),
                    STEP_RETRIES,
                )
                if conversation_row.kind == "coding":
                    default_title = request.prompt[:200]

                    async def save_generated_title() -> None:
                        await self.conversations.refresh(conversation_row)
                        if conversation_row.title != default_title:
                            return
                        title = await generate_conversation_title(
                            session.model, request.prompt, conversation_id=request.conversation_id
                        )
                        await self.conversations.update(conversation_row, {"title": title})

                    try:
                        await ctx.run_typed("generate conversation title", save_generated_title, STEP_RETRIES)
                    except restate.TerminalError as title_error:
                        logger.warning("Unable to generate conversation title %s: %s", run_id, title_error)

                async def save_completed_run() -> None:
                    await self.conversations.update(conversation_row, {"snapshot_id": checkpoint})
                    if conversation_row.kind == "setup" and conversation_row.environment_id is not None:
                        environment = await self.environments.get(conversation_row.environment_id)
                        await self.environments.update(environment, {"snapshot_id": checkpoint})
                    await self.runs.finish(agent_run)

                await ctx.run_typed("save completed run", save_completed_run, STEP_RETRIES)
        except WORKSPACE_AGENT_ERRORS as error:
            logger.warning("Workspace run %s failed (%s)", run_id, type(error).__name__)
            code = failure_code(error)
            await self._record_failure(ctx, agent_run, code)
            if code != "RunCancelled":
                await self._notify(ctx, agent_run, conversation_row, failed=True)
            if machine is not None:
                try:
                    checkpoint = await ctx.run_typed(
                        "snapshot failed run", partial(self.snapshot_workspace, machine), CLEANUP_RETRIES
                    )
                    await ctx.run_typed(
                        "save failed image",
                        partial(self.conversations.update, conversation_row, {"snapshot_id": checkpoint}),
                        STEP_RETRIES,
                    )
                except WORKSPACE_AGENT_ERRORS as cleanup_error:
                    logger.warning("Unable to snapshot failed run %s (%s)", run_id, type(cleanup_error).__name__)
                try:
                    await ctx.run_typed("stop failed sandbox", partial(self.stop_workspace, machine), CLEANUP_RETRIES)
                except WORKSPACE_AGENT_ERRORS as cleanup_error:
                    logger.warning("Unable to stop failed sandbox for %s (%s)", run_id, type(cleanup_error).__name__)
            return run_id

        try:
            await ctx.run_typed("stop sandbox", partial(self.stop_workspace, machine), STEP_RETRIES)
        except WORKSPACE_AGENT_ERRORS as cleanup_error:
            logger.warning("Unable to stop completed sandbox for %s (%s)", run_id, type(cleanup_error).__name__)
        event = RunFinishedEvent(thread_id=str(conversation_row.id), run_id=run_id)
        await ctx.run_typed(
            "publish completed run",
            partial(self.streams.append, run_id, "terminal", event.model_dump_json(by_alias=True)),
            STEP_RETRIES,
        )
        await self._notify(ctx, agent_run, conversation_row, failed=False)
        return run_id

    async def _notify(
        self, ctx: restate.Context, agent_run: AgentRun, conversation: AgentConversation, *, failed: bool
    ) -> None:
        """A notification failure must not change an already committed outcome."""

        async def notify() -> None:
            await self.notify_terminal_run(agent_run, conversation, failed=failed)

        outcome = "failed" if failed else "completed"
        try:
            await ctx.run_typed(f"notify {outcome} run", notify, STEP_RETRIES)
        except restate.TerminalError as error:
            logger.warning("Unable to notify %s run %s: %s", outcome, agent_run.id, error)

    @staticmethod
    async def workspace_backend(
        sandbox: Sandbox,
        name: str,
        snapshot_id: str | None = None,
        ref: WorkspaceRef | None = None,
    ) -> WorkspaceBackend:
        """Build the selected provider's native workspace without a custom lifecycle."""
        if isinstance(sandbox, VercelSandbox):
            return sandbox.backend(name=name, ref=ref, snapshot_id=snapshot_id)
        if isinstance(sandbox, DockerContainer):
            return await AgentRunnerService._docker_workspace(sandbox, snapshot_id=snapshot_id, ref=ref)
        return await AgentRunnerService._smol_workspace(sandbox, snapshot_id=snapshot_id, ref=ref)

    @staticmethod
    async def _docker_workspace(
        sandbox: DockerContainer[AgentDeps], *, snapshot_id: str | None, ref: WorkspaceRef | None
    ) -> WorkspaceBackend:
        """Create or attach to a native Docker workspace without snapshotting."""
        if ref is not None:
            return sandbox.backend(ref)
        if snapshot_id is not None:
            return sandbox.backend(WorkspaceRef(provider="docker", id=snapshot_id))
        if sandbox.image is None:
            raise UserError("Docker sandbox image is not configured")
        return DockerContainerBackend(
            image=sandbox.image,
            working_dir=sandbox.working_dir,
            env=sandbox.env,
            allow_internet_access=sandbox.allow_internet_access,
            docker_args=sandbox.docker_args,
            executable=sandbox.executable,
        )

    @staticmethod
    async def _smol_workspace(
        sandbox: Sandbox, *, snapshot_id: str | None, ref: WorkspaceRef | None
    ) -> WorkspaceBackend:
        """Create, restore, or attach to an upstream Smol workspace."""
        from pydantic_ai_harness.smol_sandbox import SmolSandbox, SmolSandboxBackend  # noqa: PLC0415

        if not isinstance(sandbox, SmolSandbox):
            raise UserError("Unsupported sandbox capability")
        if ref is not None:
            return sandbox.backend(ref)
        if snapshot_id is not None:
            from smol import AsyncMachine, ConnectOptions  # noqa: PLC0415

            machine = await AsyncMachine.restore_checkpoint(
                snapshot_id, f"pydantic-ai-{uuid.uuid4().hex}", ConnectOptions(target="local")
            )
            return SmolSandboxBackend(sandbox=machine, working_dir=sandbox.working_dir, env=sandbox.env)
        return SmolSandboxBackend(
            image=sandbox.image,
            cpus=sandbox.cpus,
            memory_mb=sandbox.memory_mb,
            allow_internet_access=sandbox.allow_internet_access,
            working_dir=sandbox.working_dir,
            env=sandbox.env,
        )

    @staticmethod
    async def snapshot_workspace(backend: WorkspaceBackend, *, checkpoint_dir: Path | None = None) -> str:
        """Use provider-native Vercel snapshots, local Smol checkpoints, or Docker's running container."""
        if isinstance(backend, VercelSandboxBackend):
            return await backend.snapshot()
        if isinstance(backend, DockerContainerBackend):
            await backend.working_dir()
            if backend.ref is None:
                raise WorkspaceError("Docker workspace did not report a container")
            return backend.ref.id
        from pydantic_ai_harness.smol_sandbox import SmolSandboxBackend  # noqa: PLC0415

        if not isinstance(backend, SmolSandboxBackend):
            raise UserError("Unsupported workspace provider")
        directory = await AsyncPath(checkpoint_dir or settings.AGENTS_SMOL_CHECKPOINT_DIR).expanduser()
        directory = await directory.resolve()
        await directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        machine = await backend.get_sandbox()
        checkpoint = await machine.checkpoint(str(directory / f"{uuid.uuid4().hex}.smolcheckpoint"))
        return checkpoint.id

    @staticmethod
    async def stop_workspace(backend: WorkspaceBackend) -> None:
        """Let each provider own cleanup; Docker keeps its container for the next turn."""
        if isinstance(backend, VercelSandboxBackend):
            await backend.stop()
        elif isinstance(backend, DockerContainerBackend):
            return
        elif backend.ref is not None:
            from pydantic_ai_harness.smol_sandbox import SmolSandbox  # noqa: PLC0415

            await SmolSandbox().destroy(backend.ref)

    async def run_agent[AgentDepsT](
        self,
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
        workspace: WorkspaceBackend | None = None,
    ) -> AgentRunResult:
        """Journal model results, persist tokens before delivery, and recover interrupted streams.

        A callback is skipped when Restate replays a completed model step. If a model
        callback executes again, its previous request did not commit; a protocol
        snapshot replaces that partial response before the new attempt streams.
        """
        base_history = conversation.messages if conversation is not None else []

        async def publish(identity: str, event: BaseEvent) -> None:
            await self.streams.append(run_id, identity, event.model_dump_json(by_alias=True, exclude_none=True))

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
        for raw in await self.streams.history(f"{run_id}:native"):
            await apply(json.loads(raw))

        async def events(ctx: RunContext[AgentDepsT], source: AsyncIterable[AgentStreamEvent]) -> None:
            step = ctx.run_step
            attempt = 0
            if isinstance(source, StreamedResponse):
                attempt = await self.streams.attempt(run_id, step)
                if attempt > 1:
                    reset = {"id": f"model:{step}:{attempt}:reset", "reset": True}
                    async with lock:
                        await self.streams.append(f"{run_id}:native", reset["id"], json.dumps(reset))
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
                    await self.streams.append(f"{run_id}:native", identity, json.dumps(record))
                    await apply(record)

        durable = RestateAgent(
            agent, event_stream_handler=events, auto_wrap_tools=True, run_options=RunOptions(max_attempts=3)
        )
        token = CancellationToken()
        watcher = asyncio.create_task(self.watch_cancellation(self.streams, run_id, token))
        try:
            # RestateAgent bypasses Sentry's Agent.run instrumentation.
            with sentry_sdk.new_scope() as scope:
                scope.set_conversation_id(conversation_id)
                name = agent.name or "GitEdge Agent"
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
                        # Redis journals events; Restate 1.5.2's wrapper left a coroutine unawaited.
                        event_stream_handler=events,
                        deps=deps,
                        workspace=workspace,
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
