"""Container fixtures for agent runtime tests independent of the forge server."""

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider
from redis.asyncio import Redis
from testcontainers.redis import RedisContainer

from app.clients.agent_streams import AgentStreamStore
from app.services.agent_runner import AgentRunnerService
from tests.integration.agents.containers import OLLAMA_MODEL, ollama_container

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Generator
    from contextlib import AbstractAsyncContextManager

    from testcontainers.community.ollama import OllamaContainer


type AgentModelResources = Callable[[str | None], AbstractAsyncContextManager[tuple[AgentStreamStore, OllamaModel]]]


@pytest.fixture(autouse=True)
def _clean_repositories() -> None:
    """Agent runtime tests do not need the forge's unrelated database fixtures."""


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
