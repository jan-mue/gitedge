"""Restate endpoint for one durable agent run."""

import json
import logging
import uuid
from functools import cache, partial
from pathlib import Path  # noqa: TC003 - Restate evaluates run_typed callback annotations
from typing import TYPE_CHECKING

import restate
from ag_ui.core import CustomEvent, RunErrorEvent, RunFinishedEvent, RunStartedEvent
from anyio import Path as AsyncPath
from pydantic_ai import AgentRunResult  # noqa: TC002 - Restate evaluates run_typed callback annotations
from pydantic_ai.conversation import Conversation, ConversationTypeAdapter
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.exceptions import UnexpectedModelBehavior, UsageLimitExceeded, UserError
from pydantic_ai.workspaces import CommandResult, Workspace, WorkspaceBackend, WorkspaceError, WorkspaceRef
from pydantic_ai_harness.docker_sandbox import DockerSandbox, DockerSandboxBackend
from uncalled_for import FailedDependency, Provided

from app.agents.cancellation import run_cancellable
from app.agents.coding import run_coding_agent
from app.agents.dependencies import (
    AgentRunResourcesDep,
    CodingAgentDeps,
    SetupAgentDeps,
    get_account_model,
    get_run_deps,
    inject,
)
from app.agents.setup import run_setup_agent
from app.clients.agent_conversations import PostgresConversationStore  # noqa: TC001 - Restate evaluates annotations
from app.clients.agent_repositories import configure_git, prepare_environment
from app.clients.agent_streams import AgentRunCancelledError
from app.clients.agent_traces import capture_traces, capture_worktrees
from app.config import settings
from app.exceptions import ApplicationError
from app.sandboxes.vercel import VercelSandbox, VercelSandboxBackend
from app.schemas.agent_turns import AgentTurnRequest

if TYPE_CHECKING:
    from starlette.types import ASGIApp


logger = logging.getLogger(__name__)
agent_runs = restate.Service(
    "GitEdgeAgentRuns",
    invocation_retry_policy=restate.InvocationRetryPolicy(max_attempts=3, on_max_attempts="pause"),
)
STEP_RETRIES = restate.RunOptions(max_attempts=3)
CLEANUP_RETRIES = restate.RunOptions(max_attempts=1)
AGENT_ERRORS = (
    UsageLimitExceeded,
    UserError,
    UnexpectedModelBehavior,
    WorkspaceError,
    restate.TerminalError,
    NameError,
    TypeError,
    ValueError,
)
ERROR_CODES = {error.__name__ for error in (*AGENT_ERRORS, AgentRunCancelledError)}


async def _docker_workspace[AgentDepsT](
    sandbox: DockerSandbox[AgentDepsT], *, snapshot_id: str | None, ref: WorkspaceRef | None
) -> WorkspaceBackend:
    """Create or attach to a native Docker workspace without snapshotting."""
    if ref is not None:
        return sandbox.backend(ref)
    if snapshot_id is not None:
        return sandbox.backend(WorkspaceRef(provider="docker", id=snapshot_id))
    if sandbox.image is None:
        raise UserError("Docker sandbox image is not configured")
    return DockerSandboxBackend(
        image=sandbox.image,
        working_dir=sandbox.working_dir,
        env=sandbox.env,
        allow_internet_access=sandbox.allow_internet_access,
        docker_args=sandbox.docker_args,
        executable=sandbox.executable,
    )


async def _smol_workspace(sandbox: object, *, snapshot_id: str | None, ref: WorkspaceRef | None) -> WorkspaceBackend:
    """Create, restore, or attach to an upstream Smol workspace."""
    from pydantic_ai_harness.smol_sandbox import SmolSandbox, SmolSandboxBackend  # noqa: PLC0415

    if not isinstance(sandbox, SmolSandbox):
        raise UserError("Unsupported sandbox capability")
    if ref is not None:
        return sandbox.backend(ref)
    if snapshot_id is not None:
        from smol import AsyncMachine, ConnectOptions  # noqa: PLC0415  # ty: ignore[import-not-found]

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


async def workspace_backend(
    deps: SetupAgentDeps | CodingAgentDeps, name: str, snapshot_id: str | None = None, ref: WorkspaceRef | None = None
) -> WorkspaceBackend:
    """Build the selected provider's native workspace, without a custom lifecycle interface."""
    sandbox = deps.sandbox
    if isinstance(sandbox, VercelSandbox):
        return VercelSandboxBackend(sandbox.client, name=name, ref=ref, snapshot_id=snapshot_id)
    if isinstance(sandbox, DockerSandbox):
        return await _docker_workspace(sandbox, snapshot_id=snapshot_id, ref=ref)
    return await _smol_workspace(sandbox, snapshot_id=snapshot_id, ref=ref)


async def snapshot_workspace(backend: WorkspaceBackend, *, checkpoint_dir: Path | None = None) -> str:
    """Use provider-native Vercel snapshots, local Smol checkpoints, or Docker's running container."""
    if isinstance(backend, VercelSandboxBackend):
        return await backend.snapshot()
    if isinstance(backend, DockerSandboxBackend):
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


async def stop_workspace(backend: WorkspaceBackend) -> None:
    """Let each provider own cleanup; Docker keeps its container for the next turn."""
    if isinstance(backend, VercelSandboxBackend):
        await backend.stop()
    elif isinstance(backend, DockerSandboxBackend):
        return
    elif backend.ref is not None:
        from pydantic_ai_harness.smol_sandbox import SmolSandbox  # noqa: PLC0415

        await SmolSandbox().destroy(backend.ref)


def failure_code(error: Exception) -> str:
    """Preserve known child failure categories without exposing provider error messages."""
    if isinstance(error, restate.TerminalError) and error.message in ERROR_CODES:
        return error.message
    if isinstance(error, WorkspaceError):
        return "WorkspaceError"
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
    """Authorize at execution time, resume tools lazily, and durably publish a terminal state."""
    if isinstance(resources, FailedDependency):
        raise resources.error
    store = resources.store
    turn = await store.run(uuid.UUID(run_id))
    if turn is None:
        raise restate.TerminalError("Agent run unavailable")
    session = await store.get(turn.session_id)
    machine: WorkspaceBackend | None = None

    async def load_input() -> dict:
        user = await resources.users.get(session.user_id)
        environment = await store.environment(session.environment_id)
        if not user.is_active or environment is None or environment.user_id != user.id:
            raise restate.TerminalError("Environment access revoked")
        repositories = resources.repositories
        authorization = resources.authorization
        members = await store.repositories(environment.id)
        try:
            for member in members:
                await authorization.require(await repositories.get(member), user)
        except ApplicationError as error:
            raise restate.TerminalError("Repository access revoked") from error
        conversation = await resources.conversations.load(str(session.id), scope=str(user.id))
        if conversation is None:
            conversation = Conversation(conversation_id=str(session.id))
        return {
            "status": turn.status,
            "prompt": turn.prompt,
            "model": turn.model,
            "user_id": str(user.id),
            "author_name": user.display_name or user.name,
            "author_email": str(user.email),
            "environment_id": str(environment.id),
            "snapshot": session.snapshot_id or environment.snapshot_id,
            "setup": session.kind == "setup" and not conversation.messages,
            "script": environment.setup_script,
            "instructions": environment.instructions,
            "conversation": ConversationTypeAdapter.dump_json(conversation).decode(),
            "repositories": [str(item) for item in members],
        }

    streams = resources.streams
    try:
        data = await ctx.run_typed("load authorized run", load_input, STEP_RETRIES)
        if data["status"] in {"completed", "failed", "cancelled"}:
            return run_id
        conversation = ConversationTypeAdapter.validate_json(data["conversation"])
        members = [uuid.UUID(item) for item in data["repositories"]]
        request = AgentTurnRequest(
            run_id=run_id,
            session_id=str(session.id),
            user_id=uuid.UUID(data["user_id"]),
            prompt=data["prompt"],
            model=data["model"],
            instructions=data["instructions"],
            repository_ids=members,
            coding=session.kind == "coding",
        )
        async with get_run_deps(request) as deps, get_account_model(request, resources.credentials) as model:
            if await streams.cancelled(run_id):
                raise AgentRunCancelledError("Run stopped")
            started = RunStartedEvent(thread_id=str(session.id), run_id=run_id)
            await ctx.run_typed(
                "publish started turn",
                partial(streams.append, run_id, "start", started.model_dump_json(by_alias=True)),
                STEP_RETRIES,
            )
            await ctx.run_typed("mark running", partial(store.start, turn), STEP_RETRIES)

            async def prepare_workspace() -> dict[str, str]:
                nonlocal machine
                machine = await workspace_backend(deps, f"gitedge-{run_id}", data["snapshot"])
                await machine.working_dir()
                ref = machine.ref
                if ref is None:
                    raise RuntimeError("Sandbox did not report its workspace ref")
                return {"provider": ref.provider, "id": ref.id}

            saved_ref = await ctx.run_typed("prepare workspace", prepare_workspace, STEP_RETRIES)
            if machine is None:
                machine = await workspace_backend(deps, f"gitedge-{run_id}", ref=WorkspaceRef(**saved_ref))
            setup_results: list[dict[str, str | int]] = []
            if data["setup"]:
                setup_workspace = Workspace(machine)

                async def setup_command(command: str) -> CommandResult:
                    result = await run_cancellable(
                        partial(setup_workspace.run, command, shell=True, timeout=900),  # noqa: S604 - isolated setup script
                        lambda: streams.cancelled(run_id),
                    )
                    command_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"setup:{run_id}:{command}"))
                    for stream, chunk in (("stdout", result.stdout), ("stderr", result.stderr)):
                        if chunk:
                            event = CustomEvent(
                                name="bash_output",
                                value={"command_id": command_id, "stream": stream, "chunk": chunk, "sequence": 0},
                            )
                            await streams.append(
                                run_id, f"setup:{command_id}:{stream}:0", event.model_dump_json(by_alias=True)
                            )
                    return result

                setup_results = await ctx.run_typed(
                    "prepare repositories",
                    partial(
                        prepare_environment,
                        machine,
                        deps.blobs,
                        uuid.UUID(data["environment_id"]),
                        members,
                        data["script"],
                        data["instructions"],
                        execute=setup_command,
                    ),
                    STEP_RETRIES,
                )
            await ctx.run_typed(
                "configure Git",
                partial(configure_git, machine, members, data["author_name"], data["author_email"]),
                STEP_RETRIES,
            )
            baseline = await ctx.run_typed(
                "capture baseline", partial(capture_worktrees, machine, members), STEP_RETRIES
            )
            instructions = data["instructions"] + (
                "\nThis is a setup chat. The saved setup scripts have already run. "
                "If the results satisfy the requested setup, report readiness without further tools or edits. "
                "Otherwise repair failed commands or missing requirements and save reproducible setup.sh and "
                "instructions.md in each repository's .gitedge/agents directory. Setup results: "
                + json.dumps(setup_results)
                if data["setup"]
                else ""
            )
            instructions += (
                "\nRepository paths: "
                + ", ".join(f"/workspace/{member}" for member in members)
                + ". Before changing a repository, read its AGENTS.md and .gitedge/agents/instructions.md."
            )
            if isinstance(deps, CodingAgentDeps):
                result = await run_coding_agent(
                    deps,
                    workspace=machine,
                    run_id=run_id,
                    session_id=str(session.id),
                    prompt=request.prompt,
                    model=model,
                    instructions=instructions,
                    conversation=conversation,
                    finish_stream=False,
                )
            else:
                result = await run_setup_agent(
                    deps,
                    workspace=machine,
                    run_id=run_id,
                    session_id=str(session.id),
                    prompt=request.prompt,
                    model=model,
                    instructions=instructions,
                    conversation=conversation,
                    finish_stream=False,
                )
            traces = await ctx.run_typed(
                "capture attribution", partial(capture_traces, machine, members, baseline), STEP_RETRIES
            )
            snapshot = await ctx.run_typed("snapshot sandbox", partial(snapshot_workspace, machine), STEP_RETRIES)
            await ctx.run_typed(
                "save conversation",
                partial(persist_conversation, resources.conversations, result, data["user_id"]),
                STEP_RETRIES,
            )
            await ctx.run_typed(
                "save completed run", partial(store.finish, turn, session, snapshot, traces), STEP_RETRIES
            )
            await ctx.run_typed("stop sandbox", partial(stop_workspace, machine), STEP_RETRIES)
            event = RunFinishedEvent(thread_id=str(session.id), run_id=run_id)
            await ctx.run_typed(
                "publish completed turn",
                partial(streams.append, run_id, "terminal", event.model_dump_json(by_alias=True)),
                STEP_RETRIES,
            )
            return run_id
    except AGENT_ERRORS as error:
        logger.warning("Agent run %s failed (%s)", run_id, type(error).__name__)
        # Never expose provider responses, repository data, or credential errors in notifications.
        code = failure_code(error)
        await ctx.run_typed("save failed run", partial(store.fail, turn, code), STEP_RETRIES)
        failure = RunErrorEvent(message="Agent run failed", code=code)
        await ctx.run_typed(
            "publish failed run",
            partial(streams.append, run_id, "terminal", failure.model_dump_json(by_alias=True)),
            STEP_RETRIES,
        )
        if machine is not None:
            try:
                snapshot = await ctx.run_typed(
                    "snapshot failed run", partial(snapshot_workspace, machine), CLEANUP_RETRIES
                )
                await ctx.run_typed("save failed image", partial(store.save_snapshot, session, snapshot), STEP_RETRIES)
            except (
                restate.TerminalError,
                WorkspaceError,
                UserError,
                NameError,
                TypeError,
                ValueError,
            ) as cleanup_error:
                logger.warning("Unable to snapshot failed run %s (%s)", run_id, type(cleanup_error).__name__)
            try:
                await ctx.run_typed("stop failed sandbox", partial(stop_workspace, machine), CLEANUP_RETRIES)
            except (
                restate.TerminalError,
                WorkspaceError,
                UserError,
                NameError,
                TypeError,
                ValueError,
            ) as cleanup_error:
                logger.warning("Unable to stop failed sandbox for %s (%s)", run_id, type(cleanup_error).__name__)
        return run_id


@cache
def restate_app() -> ASGIApp:
    """Expose a signed request-response ASGI endpoint compatible with Vercel Functions."""
    keys = [settings.RESTATE_IDENTITY_PUBLIC_KEY] if settings.RESTATE_IDENTITY_PUBLIC_KEY else []
    if settings.VERCEL_ENV != "development" and not keys:
        raise RuntimeError("Restate endpoint identity verification is required")
    return restate.app(services=[agent_runs], protocol="request_response", identity_keys=keys)
