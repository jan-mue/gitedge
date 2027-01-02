"""Container fixtures for agent runtime tests independent of the GitEdge server."""

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai_harness.docker_container import DockerContainer
from redis.asyncio import Redis
from testcontainers.redis import RedisContainer

from app.clients.agent_streams import AgentStreamStore
from app.config import settings
from app.services.agent_runner import AgentRunnerService
from tests.integration.agents.containers import OLLAMA_MODEL, ollama_container

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Generator
    from contextlib import AbstractAsyncContextManager

    from pydantic_ai.workspaces import WorkspaceBackend
    from pydantic_ai_harness.smol_sandbox import SmolSandbox, SmolSandboxBackend
    from testcontainers.community.ollama import OllamaContainer


type AgentModelResources = Callable[[str | None], AbstractAsyncContextManager[tuple[AgentStreamStore, OllamaModel]]]


@pytest.fixture(autouse=True)
def _clean_repositories() -> None:
    """Agent runtime tests do not need the GitEdge's unrelated database fixtures."""


@pytest.fixture(scope="session")
def agent_ollama() -> Generator[OllamaContainer]:
    with ollama_container() as container:
        container.pull_model(OLLAMA_MODEL)
        yield container


@pytest.fixture(scope="session")
def agent_redis() -> Generator[RedisContainer]:
    with RedisContainer("redis:8.6.0") as container:
        yield container


@pytest.fixture
async def agent_streams(agent_redis: RedisContainer) -> AsyncGenerator[AgentStreamStore]:
    url = f"redis://{agent_redis.get_container_host_ip()}:{agent_redis.get_exposed_port(6379)}/0"
    async with Redis.from_url(url, decode_responses=True) as redis:
        try:
            yield AgentStreamStore(redis)
        finally:
            await redis.flushdb()


@pytest.fixture
def agent_runner(agent_streams: AgentStreamStore) -> AgentRunnerService:
    """Build the low-level runner with the real stream store and no orchestrator state."""
    runner = AgentRunnerService.__new__(AgentRunnerService)
    runner.streams = agent_streams
    return runner


@pytest.fixture
def agent_model_resources(agent_redis: RedisContainer, agent_ollama: OllamaContainer) -> AgentModelResources:
    """Create network clients on the requesting loop, including the SDK harness's server loop."""

    @asynccontextmanager
    async def resources(endpoint: str | None) -> AsyncGenerator[tuple[AgentStreamStore, OllamaModel]]:
        url = f"redis://{agent_redis.get_container_host_ip()}:{agent_redis.get_exposed_port(6379)}/0"
        provider = OllamaProvider(base_url=endpoint or f"{agent_ollama.get_endpoint()}/v1", api_key="ollama")
        try:
            async with Redis.from_url(url, decode_responses=True) as client:
                yield AgentStreamStore(client), OllamaModel(OLLAMA_MODEL, provider=provider)
        finally:
            await provider.client.close()

    return resources


@pytest.fixture
def docker_sandbox_capability() -> DockerContainer:
    """Use the configured development image without outbound network access."""
    return DockerContainer(image=settings.docker_image, allow_internet_access=False)


@pytest.fixture
async def agent_sandbox() -> AsyncGenerator[WorkspaceBackend]:
    """Reach the test Git server bound to the Linux host's loopback interface."""
    docker_sandbox_capability = DockerContainer(
        image=settings.docker_image, allow_internet_access=True, docker_args=("--network=host",)
    )
    backend = await AgentRunnerService.workspace_backend(docker_sandbox_capability, "publication")
    try:
        yield backend
    finally:
        if backend.ref is not None:
            await docker_sandbox_capability.destroy(backend.ref)


@pytest.fixture(scope="session")
def smol_sandbox_capability() -> SmolSandbox:
    smol = pytest.importorskip("smol")
    available, _code, reason = smol.local_availability()
    if not available:
        pytest.skip(reason or "Native virtualization is unavailable")
    sandbox = pytest.importorskip("pydantic_ai_harness.smol_sandbox")
    return sandbox.SmolSandbox(image=settings.smol_image, allow_internet_access=False)


@pytest.fixture
async def smol_sandbox(smol_sandbox_capability: SmolSandbox) -> AsyncGenerator[SmolSandboxBackend]:
    sandbox = pytest.importorskip("pydantic_ai_harness.smol_sandbox")
    backend = sandbox.SmolSandboxBackend(image=smol_sandbox_capability.image, allow_internet_access=False)
    try:
        await backend.working_dir()
        yield backend
    finally:
        await AgentRunnerService.stop_workspace(backend)
