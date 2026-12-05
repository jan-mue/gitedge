"""Provider metadata and OpenCode model catalogs for agent chat."""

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
    requires_base_url: bool = False
    secret_required: bool = True
    default_base_url: str | None = None


OPENCODE_SERVICES: dict[str, ServiceName] = {"opencode-zen": "opencode", "opencode-go": "opencode-go"}

OPENCODE_MODELS_CACHE_GROUP = "agent-models"
_OPENCODE_MODELS_CACHE_VERSION = "v1"
_MODEL_IDS = TypeAdapter(list[str])

AGENT_PROVIDERS: dict[str, ProviderSpec] = {
    "ollama": ProviderSpec(
        label="Ollama",
        requires_base_url=True,
        secret_required=False,
        default_base_url="http://localhost:11434/v1",
    ),
    "opencode-zen": ProviderSpec(label="OpenCode Zen"),
    "opencode-go": ProviderSpec(label="OpenCode Go"),
}


async def opencode_models(provider: str, cache: AbstractCacheClient) -> list[str]:
    """List the current chat models for one OpenCode service."""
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
