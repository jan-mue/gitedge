from __future__ import annotations

import asyncio
import inspect
import uuid
from collections.abc import AsyncGenerator  # noqa: TC003 - injector inspects this test's provider annotations
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.models.test import TestModel
from pydantic_ai.workspaces import WorkspaceRef
from pydantic_ai_harness.docker_container import DockerContainer
from uncalled_for import Depends, FailedDependency, without_dependencies
from vercel.sandbox import SandboxClient, SnapshotSource

from app.agents.coding import CodingAgentDeps
from app.agents.dependencies import (
    SetupDepsDep,
    get_agent_factory,
    get_gitedge_scope,
    get_sandbox,
    inject,
)
from app.agents.gitedge import GitEdge
from app.agents.main import run
from app.agents.setup import SetupAgentDeps
from app.config import settings
from app.sandboxes.vercel import VercelSandbox, VercelSandboxBackend
from app.schemas.agent_runs import AgentRunRequest
from app.services.agent_collaboration import GitEdgeScope
from app.services.agent_runner import AgentRunnerService

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


def test_provider_capabilities_use_injected_clients(mocker: MockerFixture) -> None:
    vercel = mocker.create_autospec(SandboxClient, instance=True)
    capability = get_sandbox(vercel)
    assert isinstance(capability, VercelSandbox)
    assert capability.client is vercel


SHARED_IMAGE = "vcr.vercel.com/team/project/agent:abc123"


@pytest.mark.parametrize("snapshot_id", [None, "snap_saved"])
async def test_vercel_uses_shared_image_only_for_new_workspaces(mocker: MockerFixture, snapshot_id: str | None) -> None:
    mocker.patch.object(settings, "AGENTS_SANDBOX_IMAGE", SHARED_IMAGE)
    client = mocker.create_autospec(SandboxClient, instance=True)
    machine = mocker.Mock()
    machine.run_command = mocker.AsyncMock(return_value=mocker.Mock(returncode=0))
    client.get_or_create_sandbox.return_value = (machine, True)

    backend = await AgentRunnerService.workspace_backend(get_sandbox(client), "test", snapshot_id=snapshot_id)
    await backend.working_dir()
    client.get_or_create_sandbox.assert_awaited_once_with(
        name="test",
        image=SHARED_IMAGE if snapshot_id is None else None,
        source=SnapshotSource(snapshot_id=snapshot_id) if snapshot_id else None,
        persistent=True,
        execution_time_limit=settings.AGENTS_SANDBOX_TIMEOUT,
    )


def test_smol_uses_shared_image(mocker: MockerFixture) -> None:
    smol = pytest.importorskip("pydantic_ai_harness.smol_sandbox")
    mocker.patch.object(settings, "AGENTS_SANDBOX", "smol")
    mocker.patch.object(settings, "AGENTS_SANDBOX_IMAGE", SHARED_IMAGE)
    sandbox = get_sandbox(None)
    assert isinstance(sandbox, smol.SmolSandbox)
    assert sandbox.image == SHARED_IMAGE


@pytest.mark.parametrize("image", [None, SHARED_IMAGE])
def test_docker_capability_uses_configured_resources(mocker: MockerFixture, image: str | None) -> None:
    mocker.patch.object(settings, "AGENTS_SANDBOX_IMAGE", image)
    mocker.patch.object(settings, "AGENTS_SANDBOX", "docker")
    mocker.patch.object(settings, "AGENTS_DOCKER_IMAGE", "example/image")
    mocker.patch.object(settings, "AGENTS_DOCKER_CPUS", 3)
    mocker.patch.object(settings, "AGENTS_DOCKER_MEMORY_MB", 1024)
    mocker.patch.object(settings, "AGENTS_DOCKER_ALLOW_INTERNET_ACCESS", True)
    capability = get_sandbox(None)
    assert isinstance(capability, DockerContainer)
    assert capability.image == (image or "example/image")
    assert capability.allow_internet_access is True
    assert capability.docker_args == (
        "--add-host=host.docker.internal:host-gateway",
        "--cpus",
        "3",
        "--memory",
        "1024m",
    )


async def test_explicit_deps_bypass_production_graph(mocker: MockerFixture) -> None:
    deps = SetupAgentDeps(sandbox=mocker.Mock())

    @without_dependencies
    async def execute(injected: SetupDepsDep) -> SetupAgentDeps:
        return injected

    assert await execute(injected=deps) is deps


async def test_chained_dependencies_cache_resources_and_close_on_call_loop(mocker: MockerFixture) -> None:
    lifecycle: list[tuple[str, int]] = []
    vercel = mocker.create_autospec(SandboxClient, instance=True)

    @asynccontextmanager
    async def client() -> AsyncGenerator[SandboxClient]:
        lifecycle.append(("open", id(asyncio.get_running_loop())))
        try:
            yield vercel
        finally:
            await vercel.aclose()
            lifecycle.append(("close", id(asyncio.get_running_loop())))

    @inject
    async def dependencies(
        first: object = Depends(get_sandbox, vercel=Depends(client)),
        second: object = Depends(get_sandbox, vercel=Depends(client)),
    ) -> None:
        assert isinstance(first, VercelSandbox)
        assert first is second
        assert first.client is vercel
        assert len(lifecycle) == 1

    await dependencies()
    assert lifecycle[0][1] == lifecycle[1][1]
    assert [event[0] for event in lifecycle] == ["open", "close"]
    vercel.aclose.assert_awaited_once()


def test_gitedge_composes_with_workspace_resources(mocker: MockerFixture) -> None:
    sandbox = mocker.Mock()
    collaboration = mocker.Mock()
    scope = GitEdgeScope(user_id=uuid.uuid4(), conversation_id=uuid.uuid4(), repository_ids=(uuid.uuid4(),))
    deps = CodingAgentDeps(sandbox=sandbox, gitedge=GitEdge(service=collaboration, scope=scope))
    assert deps.sandbox is sandbox
    assert deps.gitedge.service is collaboration
    assert deps.gitedge.scope is scope


async def test_dependency_failure_is_raised_for_restate_retry(mocker: MockerFixture) -> None:
    error = ConnectionError("dependency unavailable")
    failed = FailedDependency("runner", error)
    with pytest.raises(ConnectionError, match="dependency unavailable"):
        await run(
            mocker.Mock(),
            "run",
            runner=failed,  # ty: ignore[invalid-argument-type] - exercise failed injection
        )


def test_gitedge_scope_uses_server_selected_request_identity() -> None:
    request = AgentRunRequest(
        run_id=str(uuid.uuid4()),
        conversation_id=str(uuid.uuid4()),
        user_id=uuid.uuid4(),
        prompt="Inspect the repository",
        model="ollama:real-model",
        instructions="Project conventions",
        repository_ids=[uuid.uuid4()],
        coding=True,
    )
    scope = get_gitedge_scope(request)
    assert scope.user_id == request.user_id
    assert scope.conversation_id == uuid.UUID(request.conversation_id)
    assert scope.repository_ids == tuple(request.repository_ids)


@pytest.mark.parametrize("coding", [False, True])
async def test_factory_binds_authorized_scope_and_shares_resources(mocker: MockerFixture, coding: bool) -> None:
    request = AgentRunRequest(
        run_id=str(uuid.uuid4()),
        conversation_id=str(uuid.uuid4()),
        user_id=uuid.uuid4(),
        prompt="Inspect",
        model="ollama:real-model",
        instructions="Project conventions",
        repository_ids=[uuid.uuid4()],
        coding=coding,
    )
    model = TestModel()
    context = mocker.MagicMock()
    context.__aenter__.return_value = model
    account = mocker.patch("app.agents.dependencies.account_model", return_value=context)
    sandbox = VercelSandbox(client=mocker.create_autospec(SandboxClient, instance=True))
    setup = SetupAgentDeps(sandbox=sandbox)
    collaboration = mocker.Mock()
    credentials = mocker.Mock()
    repositories = mocker.Mock()
    repositories.get_by_ids = mocker.AsyncMock(return_value=[])
    factory = get_agent_factory(credentials, setup, sandbox, collaboration, repositories)
    account.assert_not_called()
    async with factory(request) as (agent, deps, resolved):
        assert resolved is model
        assert agent.deps_type is type(deps)
        if coding:
            assert isinstance(deps, CodingAgentDeps)
            repositories.get_by_ids.assert_awaited_once_with(request.repository_ids)
            assert deps.gitedge.scope == get_gitedge_scope(request)
            assert deps.gitedge.service is collaboration
            assert deps.sandbox is sandbox
        else:
            repositories.get_by_ids.assert_not_awaited()
            assert deps is setup
    context.__aexit__.assert_awaited_once()
    account.assert_called_once_with(
        request.model, request.user_id, credentials, conversation_id=request.conversation_id
    )


async def test_inject_preserves_typed_public_signature_and_positional_calls() -> None:
    resource = object()

    def provide_resource() -> object:
        return resource

    @inject
    async def handler(ctx: object, request: str, dependency: object = Depends(provide_resource)) -> str:
        assert ctx is not None
        assert dependency is resource
        return request

    signature = inspect.signature(handler)
    assert list(signature.parameters) == ["ctx", "request"]
    assert signature.parameters["request"].annotation is str
    assert signature.return_annotation is str
    assert await handler(object(), "positional") == "positional"
    assert await handler(ctx=object(), request="keyword") == "keyword"


async def test_explicit_dependency_keywords_bypass_resolution() -> None:
    def unavailable() -> object:
        raise AssertionError("An explicit dependency must bypass its provider")

    @inject
    async def handler(ctx: object, request: str, dependency: object = Depends(unavailable)) -> object:
        del ctx, request
        return dependency

    resource = object()
    assert await handler(object(), "override", dependency=resource) is resource


@pytest.mark.parametrize("failure", [False, True])
async def test_nested_dependency_lifetime_caching_and_failure_cleanup(*, failure: bool) -> None:
    lifecycle: list[str] = []
    resource = object()

    @asynccontextmanager
    async def provide_resource() -> AsyncGenerator[object]:
        lifecycle.append("open")
        try:
            yield resource
        finally:
            lifecycle.append("close")

    def provide_nested(value: object = Depends(provide_resource)) -> object:
        return value

    @inject
    async def handler(
        ctx: object,
        request: str,
        first: object = Depends(provide_nested),
        second: object = Depends(provide_nested),
    ) -> str:
        del ctx
        assert first is second is resource
        assert lifecycle == ["open"]
        if failure:
            raise ValueError("interrupted")
        return request

    if failure:
        with pytest.raises(ValueError, match="interrupted"):
            await handler(object(), "failure")
    else:
        assert await handler(object(), "success") == "success"
    assert lifecycle == ["open", "close"]


async def test_handler_without_dependencies_retains_normal_defaults() -> None:
    @inject
    async def handler(ctx: object, request: str = "default") -> str:
        del ctx
        return request

    assert await handler(object()) == "default"
    assert inspect.signature(handler).return_annotation is str


@pytest.mark.parametrize("cwd", [None, "/workspace/repo with spaces"])
async def test_vercel_command_decodes_binary_output(mocker: MockerFixture, cwd: str | None) -> None:
    client = mocker.create_autospec(SandboxClient, instance=True)
    machine = client.get_sandbox.return_value
    machine.run_command = mocker.AsyncMock(
        side_effect=[mocker.Mock(returncode=0), mocker.Mock(returncode=7, stdout=b"ok\n", stderr=b"error\xff")]
    )
    backend = VercelSandboxBackend(client, ref=WorkspaceRef(provider="vercel", id="test"))
    env = {"GREETING": "hello world"}
    command = ["printf", "%s", "$GREETING"]
    if cwd is None:
        result = await backend.run(command, env=env, timeout=5)
    else:
        result = await backend.run_in_directory(command, cwd=cwd, env=env, timeout=5)
    machine.run_command.assert_awaited_with(
        "printf", ["%s", "$GREETING"], cwd=cwd or "/workspace", env=env, capture_output=True, kill_after=5, sudo=True
    )
    assert (result.exit_code, result.stdout, result.stderr) == (7, "ok\n", "error\ufffd")
