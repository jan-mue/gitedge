"""Per-account model resolution for deployment-managed Ollama and OpenCode."""

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import httpx2
import restate
from pydantic import BaseModel, Field
from pydantic_ai.exceptions import UserError
from pydantic_ai.models import create_async_httpx2_client
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.settings import ModelSettings

from app._vendor.pydantic_ai_opencode import CatalogError, opencode_model
from app.agents.catalog import OPENCODE_SERVICES, opencode_models
from app.config import settings

if TYPE_CHECKING:
    import uuid
    from collections.abc import AsyncGenerator

    from pydantic_ai.models import Model

    from app.clients.agent_credentials import AgentCredentialStore
    from app.clients.cache import AbstractCacheClient

DISCOVERY_TIMEOUT = 5.0


class _OllamaModel(BaseModel):
    """The subset of Ollama's native model metadata used for filtering."""

    name: str
    capabilities: list[str] = Field(default_factory=list)


class _OllamaTags(BaseModel):
    """Response from Ollama's native model listing endpoint."""

    models: list[_OllamaModel] = Field(default_factory=list)


async def _ollama_models() -> list[str]:
    """List completion models from Ollama, excluding embedding-only models."""
    base_url = settings.AGENTS_OLLAMA_BASE_URL
    if not base_url:
        return []
    api_base = base_url.rstrip("/").removesuffix("/v1")
    async with create_async_httpx2_client(timeout=DISCOVERY_TIMEOUT) as client:
        response = await client.get(f"{api_base}/api/tags")
        response.raise_for_status()
    tags = _OllamaTags.model_validate(response.json())
    return [
        f"ollama:{model.name}" for model in tags.models if not model.capabilities or "completion" in model.capabilities
    ]


async def resolve_model(
    identifier: str,
    *,
    secret: str | None = None,
    conversation_id: str | None = None,
) -> Model:
    """Resolve a provider-qualified identifier without accepting browser-supplied models."""
    provider, separator, model = identifier.partition(":")
    if not separator or not model:
        raise UserError("A provider-qualified model is required")
    if provider == "ollama":
        base_url = settings.AGENTS_OLLAMA_BASE_URL
        if not base_url:
            raise UserError("Ollama is not enabled")
        return OllamaModel(model, provider=OllamaProvider(base_url=base_url))
    if provider in OPENCODE_SERVICES:
        if not secret:
            raise UserError("An OpenCode API key is required")
        headers = {"User-Agent": "GitEdge/0.1.0"}
        if conversation_id is not None:
            headers["x-opencode-session"] = conversation_id
        try:
            return await opencode_model(
                f"{OPENCODE_SERVICES[provider]}/{model}",
                api_key=secret,
                settings=ModelSettings(extra_headers=headers),
            )
        except (httpx2.HTTPError, CatalogError) as error:
            raise restate.TerminalError("Unable to load the OpenCode model catalog") from error
    raise UserError("Unsupported model provider")


async def available_models(
    user_id: uuid.UUID,
    credentials: AgentCredentialStore,
    cache: AbstractCacheClient,
) -> list[str]:
    """List models available through the account's connections and deployment settings."""
    connections = {connection.provider: connection for connection in await credentials.list_for_user(user_id)}
    models = await _ollama_models()
    opencode_providers = [provider for provider in OPENCODE_SERVICES if provider in connections]
    for catalog in await asyncio.gather(*(opencode_models(provider, cache) for provider in opencode_providers)):
        models.extend(catalog)
    return list(dict.fromkeys(models))


@asynccontextmanager
async def account_model(
    identifier: str,
    user_id: uuid.UUID,
    credentials: AgentCredentialStore,
    *,
    conversation_id: str | None = None,
) -> AsyncGenerator[Model]:
    """Resolve a model from deployment settings or the account's stored connection."""
    provider = identifier.partition(":")[0]
    if provider == "ollama":
        model = await resolve_model(identifier)
    else:
        connection = await credentials.connection(user_id, provider)
        if connection is None:
            raise UserError(f"Configure {provider} in AI credentials")
        model = await resolve_model(
            identifier,
            secret=credentials.decrypt(connection),
            conversation_id=conversation_id,
        )
    async with model:
        yield model
