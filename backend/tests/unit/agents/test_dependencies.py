from __future__ import annotations

import asyncio
import inspect
import uuid
from collections.abc import AsyncGenerator  # noqa: TC003 - injector inspects this test's provider annotations
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest
from pydantic_ai_harness.docker_container import DockerContainer
from uncalled_for import Depends, FailedDependency, resolved_dependencies, without_dependencies
from vercel.sandbox import SandboxClient

from app.agents.coding import AgentForgeScope, CodingAgentDeps
from app.agents.dependencies import (
    SetupDepsDep,
    get_account_model,
    get_forge_scope,
    get_sandbox,
    inject,
)
from app.agents.main import run
from app.agents.setup import SetupAgentDeps
from app.config import settings
from app.sandboxes.vercel import VercelSandbox
from app.schemas.agent_runs import AgentRunRequest

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


def test_provider_capabilities_use_injected_clients(mocker: MockerFixture) -> None:
    vercel = mocker.create_autospec(SandboxClient, instance=True)
    capability = get_sandbox(vercel)
    assert isinstance(capability, VercelSandbox)
    assert capability.client is vercel


def test_docker_capability_uses_configured_resources(mocker: MockerFixture) -> None:
    mocker.patch.object(settings, "AGENTS_SANDBOX", "docker")
    mocker.patch.object(settings, "AGENTS_DOCKER_IMAGE", "example/image")
    mocker.patch.object(settings, "AGENTS_DOCKER_CPUS", 3)
    mocker.patch.object(settings, "AGENTS_DOCKER_MEMORY_MB", 1024)
    mocker.patch.object(settings, "AGENTS_DOCKER_ALLOW_INTERNET_ACCESS", True)
    capability = get_sandbox(None)
    assert isinstance(capability, DockerContainer)
    assert capability.image == "example/image"
    assert capability.allow_internet_access is True
    assert capability.docker_args == ("--cpus", "3", "--memory", "1024m")


async def test_explicit_deps_bypass_production_graph(mocker: MockerFixture) -> None:
    deps = SetupAgentDeps(blobs=mocker.Mock(), sandbox=mocker.Mock())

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

    async def dependencies(
        first: object = Depends(get_sandbox, vercel=Depends(client)),
        second: object = Depends(get_sandbox, vercel=Depends(client)),
    ) -> None:
        del first, second

    async with resolved_dependencies(dependencies) as values:
        assert isinstance(values["first"], VercelSandbox)
        assert values["first"] is values["second"]
        assert values["first"].client is vercel
        assert len(lifecycle) == 1
    assert lifecycle[0][1] == lifecycle[1][1]
    assert [event[0] for event in lifecycle] == ["open", "close"]
    vercel.aclose.assert_awaited_once()


def test_forge_composes_with_workspace_resources(mocker: MockerFixture, fake_stores: FakeStores) -> None:
    sandbox = mocker.Mock()
    forge = mocker.Mock()
    scope = AgentForgeScope(user_id=uuid.uuid4(), conversation_id=uuid.uuid4(), repository_ids=(uuid.uuid4(),))
    deps = CodingAgentDeps(blobs=fake_stores.blob, sandbox=sandbox, forge=forge, forge_scope=scope)
    assert deps.blobs is fake_stores.blob
    assert deps.sandbox is sandbox
    assert deps.forge is forge
    assert deps.forge_scope is scope


async def test_dependency_failure_is_raised_for_restate_retry(mocker: MockerFixture) -> None:
    error = ConnectionError("dependency unavailable")
    failed = FailedDependency("run_agent", error)
    with pytest.raises(ConnectionError, match="dependency unavailable"):
        await run(
            mocker.Mock(),
            "run",
            run_agent=failed,  # ty: ignore[invalid-argument-type] - exercise failed injection
            runner=mocker.Mock(),
        )


def test_forge_scope_uses_server_selected_request_identity() -> None:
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
    scope = get_forge_scope(request)
    assert scope.user_id == request.user_id
    assert scope.conversation_id == uuid.UUID(request.conversation_id)
    assert scope.repository_ids == tuple(request.repository_ids)


async def test_model_dependency_uses_account_credentials_with_session_scope(mocker: MockerFixture) -> None:
    request = mocker.Mock(model="ollama:real-model", user_id=uuid.uuid4(), conversation_id=str(uuid.uuid4()))
    model = mocker.MagicMock()
    credentials = mocker.MagicMock()
    credentials.__aenter__.return_value = model
    account = mocker.patch("app.agents.dependencies.account_model", return_value=credentials)

    async with get_account_model(request, mocker.Mock()) as resolved:
        assert resolved is model

    credentials.__aexit__.assert_awaited_once()
    assert account.call_args.args[:2] == (request.model, request.user_id)
    assert account.call_args.kwargs["conversation_id"] == request.conversation_id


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
