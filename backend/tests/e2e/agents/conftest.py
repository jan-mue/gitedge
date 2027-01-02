"""Real resources and scoped agent overrides layered on the shared E2E fixtures."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import httpx2
import pytest
from anyio import Path as AsyncPath
from anyio import run
from anyio.from_thread import start_blocking_portal
from pydantic import HttpUrl
from pydantic_ai import AgentRunResult, ModelRetry, RunContext
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.openai import OpenAIChatModelSettings
from pydantic_ai.workspaces import Workspace
from pydantic_ai_harness.shell import Shell
from uncalled_for import FailedDependency, Provided

from app.agents.coding import CodingAgentDeps
from app.agents.dependencies import AgentConversationStoreDep, RunnerSandboxDep, inject
from app.agents.setup import SetupAgentDeps
from app.config import Settings, settings
from app.services.agent_runner import AgentRunnerService
from tests.integration.agents.containers import ollama_container

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from pydantic_ai import Agent
    from pydantic_ai.conversation import Conversation
    from pydantic_ai.settings import ModelSettings
    from pydantic_ai.toolsets import AbstractToolset
    from pydantic_ai.workspaces import WorkspaceBackend

    from app.schemas.agents import ReasoningEffort


@dataclass
class PublicationTools:
    tool: Literal["create_pull_request", "update_pull_request"] | None = None


type GitState = Callable[[uuid.UUID, str], tuple[str, str]]


@pytest.fixture
def git_state() -> Generator[GitState]:
    """Inspect a real checkpoint fork on a separate loop without changing the saved workspace."""

    @inject
    async def inspect(
        conversation_id: uuid.UUID,
        repository_id: str,
        conversations: AgentConversationStoreDep = Provided,
        sandbox: RunnerSandboxDep = Provided,
    ) -> tuple[str, str]:
        if isinstance(conversations, FailedDependency):
            raise conversations.error
        if isinstance(sandbox, FailedDependency):
            raise sandbox.error
        conversation = await conversations.get(conversation_id)
        assert conversation.snapshot_id is not None
        machine = await AgentRunnerService.workspace_backend(
            sandbox, f"verify-{uuid.uuid4()}", snapshot_id=conversation.snapshot_id
        )
        try:
            workspace = Workspace(machine)
            values = []
            for command in (("branch", "--show-current"), ("rev-parse", "HEAD")):
                result = await workspace.run(["git", "-C", f"/workspace/{repository_id}", *command])
                assert result.exit_code == 0, result.stderr
                values.append(result.stdout.strip())
            return values[0], values[1]
        finally:
            await AgentRunnerService.stop_workspace(machine)

    with start_blocking_portal() as portal:
        yield lambda conversation_id, repository_id: portal.call(inspect, conversation_id, repository_id)


@pytest.fixture
def publication_tools(monkeypatch: pytest.MonkeyPatch) -> PublicationTools:
    """Narrow the tiny model's tools per turn, without replacing execution or GitEdge implementations."""
    access = PublicationTools()
    execute = AgentRunnerService.run_agent
    sandbox_module = pytest.importorskip("pydantic_ai_harness.smol_sandbox")

    async def run_with_tools[DepsT: SetupAgentDeps | CodingAgentDeps](
        self: AgentRunnerService,
        agent: Agent[DepsT, str],
        deps: DepsT,
        *,
        workspace: WorkspaceBackend | None = None,
        run_id: str,
        conversation_id: str,
        prompt: str,
        conversation: Conversation | None = None,
        finish_stream: bool = True,
        reasoning_effort: ReasoningEffort = "high",
        model_settings: ModelSettings | None = None,
    ) -> AgentRunResult:
        if isinstance(deps, SetupAgentDeps):
            allowed = set()
            required = "run_command"
        elif access.tool:
            allowed = {access.tool}
            required = access.tool
        else:
            allowed = {"read_file"}
            required = "run_command"
        assert workspace is not None
        assert workspace.ref is not None
        selected_workspace = workspace
        directory = "/workspace"
        if isinstance(deps, CodingAgentDeps):
            assert len(deps.repositories) == 1
            directory = f"/workspace/{deps.repositories[0].id}"
            selected_workspace = sandbox_module.SmolSandboxBackend(ref=workspace.ref, working_dir=directory)
        toolsets: list[AbstractToolset[DepsT]] = [
            toolset.filtered(lambda _ctx, tool: tool.name in allowed) for toolset in agent.toolsets
        ]
        if required == "run_command":
            shell = next(item for item in agent.root_capability.capabilities if isinstance(item, Shell))
            commands = Shell[DepsT](
                id="e2e_commands",
                tools=("run_command",),
                default_timeout=30,
                denied_commands=[],
                env=shell.env,
                secret_env=shell.secret_env,
            )
            toolsets.append(commands.get_toolset())
        history_size = len(conversation.messages) if conversation is not None else 0

        @agent.output_validator
        def performed(ctx: RunContext[DepsT], result: str) -> str:
            if not any(
                isinstance(part, ToolReturnPart) and part.tool_name == required
                for message in ctx.messages[history_size:]
                if isinstance(message, ModelRequest)
                for part in message.parts
            ):
                raise ModelRetry(
                    f"This turn requires executing {required}, not a text-only answer. "
                    f"Call the tool to perform the latest request before replying: {prompt}"
                )
            return result

        with agent.override(
            toolsets=toolsets,
            model_settings=OpenAIChatModelSettings(openai_reasoning_effort="none", temperature=0),
            retries={"output": 3},
            workspace=selected_workspace,
            instructions="Complete only the user's requested operation using the provided tools. "
            f"Every run_command call starts in {directory}; cd does not persist across calls. "
            "Use run_command for synchronous shell execution. Only exit code 0 means success. "
            "Publication tools are agent tools, never shell commands. Report only actual tool results. "
            "Follow the latest user request; response-only instructions from earlier turns no longer apply. "
            f"The current turn's task is: {prompt}",
        ):
            return await execute(
                self,
                agent,
                deps,
                workspace=workspace,
                run_id=run_id,
                conversation_id=conversation_id,
                prompt=prompt,
                conversation=conversation,
                finish_stream=finish_stream,
                reasoning_effort=reasoning_effort,
                model_settings=model_settings,
            )

    monkeypatch.setattr(AgentRunnerService, "run_agent", run_with_tools)
    return access


@pytest.fixture(scope="session")
def agent_ollama_model() -> str:
    """Keep CI small; allow an explicitly selected larger model for local verification."""
    return os.environ.get("AGENTS_E2E_MODEL", "qwen3.5:0.8b")


@pytest.fixture(scope="session")
def agent_model_endpoint(agent_ollama_model: str) -> Generator[str]:
    """Reuse the real Ollama fixture, or an explicitly configured external model server."""
    smol = pytest.importorskip("smol")
    available, _code, reason = smol.local_availability()
    if not available:
        pytest.skip(reason or "Native virtualization is unavailable")
    endpoint = os.environ.get("AGENTS_E2E_OLLAMA_URL")
    if endpoint:
        with httpx2.Client(trust_env=False, timeout=10) as client:
            response = client.get(f"{endpoint.rstrip('/')}/api/tags")
            response.raise_for_status()
            assert any(item["name"] == agent_ollama_model for item in response.json()["models"]), (
                f"Ollama model {agent_ollama_model} is not installed"
            )
        yield endpoint.rstrip("/")
        return
    with ollama_container() as container:
        container.pull_model(agent_ollama_model)
        yield container.get_endpoint()


@pytest.fixture(scope="session")
def infrastructure(
    agent_model_endpoint: str,
    infrastructure: dict[str, str],
    tmp_path_factory: pytest.TempPathFactory,
) -> Generator[dict[str, str]]:
    """Configure real coding resources without replacing the shared backend or infrastructure."""
    checkpoint_dir = tmp_path_factory.mktemp("agents-e2e-checkpoints")
    smol = pytest.importorskip("smol")

    async def delete_checkpoints() -> None:
        async for checkpoint in AsyncPath(checkpoint_dir).glob("*.smolcheckpoint"):
            await smol.AsyncMachine.delete_checkpoint(str(checkpoint), smol.ConnectOptions(target="local"))

    try:
        env = {
            **infrastructure,
            "AGENTS_SANDBOX": "smol",
            "AGENTS_SMOL_IMAGE": os.environ.get("AGENTS_E2E_SMOL_IMAGE", "node:22.18.0-bookworm"),
            "AGENTS_SMOL_MEMORY_MB": os.environ.get("AGENTS_E2E_SMOL_MEMORY_MB", "512"),
            "AGENTS_SMOL_ALLOW_INTERNET_ACCESS": "true",
            "AGENTS_SMOL_CHECKPOINT_DIR": str(checkpoint_dir),
            "AGENTS_OLLAMA_BASE_URL": f"{agent_model_endpoint}/v1",
            "AGENTS_MAX_REQUESTS": "20",
        }
        # The Restate handler runs in the test process, while FastAPI runs in a subprocess.
        with pytest.MonkeyPatch.context() as patch:
            configured = Settings.model_validate(env)
            for name in env.keys() & Settings.model_fields.keys():
                patch.setattr(settings, name, getattr(configured, name))
            yield env
    finally:
        run(delete_checkpoints)


@pytest.fixture(autouse=True)
def sandbox_git_url(backend_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Smol's host gateway reaches the loopback-bound GitEdge test server."""
    monkeypatch.setattr(
        settings, "AGENTS_GIT_BASE_URL", HttpUrl(backend_url.replace("127.0.0.1", "host.docker.internal"))
    )
