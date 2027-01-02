"""Provider metadata and OpenCode model catalogs for agent runs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from app._vendor.pydantic_ai_opencode.registry import list_model_info
from app.config import settings

if TYPE_CHECKING:
    from app._vendor.pydantic_ai_opencode.registry import ServiceName
    from app.clients.cache import AbstractCacheClient


@dataclass(frozen=True, kw_only=True)
class ProviderSpec:
    """How a provider is configured and authenticated."""

    label: str
    editable: bool = True
    secret_required: bool = True


OPENCODE_SERVICES: dict[str, ServiceName] = {"opencode-zen": "opencode", "opencode-go": "opencode-go"}

OPENCODE_MODELS_CACHE_GROUP = "agent-models"
_OPENCODE_MODELS_CACHE_VERSION = "v1"
_MODEL_IDS = TypeAdapter(list[str])

OLLAMA_PROVIDER = ProviderSpec(label="Ollama", editable=False, secret_required=False)

AGENT_PROVIDERS: dict[str, ProviderSpec] = {
    "opencode-zen": ProviderSpec(label="OpenCode Zen"),
    "opencode-go": ProviderSpec(label="OpenCode Go"),
}


def agent_providers() -> dict[str, ProviderSpec]:
    """Return editable providers plus deployment-managed Ollama when enabled."""
    providers = dict(AGENT_PROVIDERS)
    if settings.AGENTS_OLLAMA_BASE_URL:
        providers = {"ollama": OLLAMA_PROVIDER, **providers}
    return providers


async def opencode_models(provider: str, cache: AbstractCacheClient) -> list[str]:
    """List the current completion models for one OpenCode service."""
    cache_key = f"opencode-model-ids:{_OPENCODE_MODELS_CACHE_VERSION}:{provider}"
    cached = await cache.get(cache_key, group=OPENCODE_MODELS_CACHE_GROUP)
    if cached is not None:
        return _MODEL_IDS.validate_json(cached)

    service = OPENCODE_SERVICES[provider]
    models = [f"{provider}:{info.name}" for info in await list_model_info(service)]
    await cache.set(
        cache_key,
        _MODEL_IDS.dump_json(models).decode(),
        ttl=settings.OPENCODE_MODELS_CACHE_TTL,
        group=OPENCODE_MODELS_CACHE_GROUP,
    )
    return models
