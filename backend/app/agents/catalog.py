"""Provider metadata and OpenCode model catalogs for agent chat."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app._vendor.pydantic_ai_opencode.registry import MODEL_REGISTRIES

if TYPE_CHECKING:
    from app._vendor.pydantic_ai_opencode.registry import ServiceName


@dataclass(frozen=True, kw_only=True)
class ProviderSpec:
    """How a provider is configured and authenticated."""

    label: str
    requires_base_url: bool = False
    secret_required: bool = True
    default_base_url: str | None = None


OPENCODE_SERVICES: dict[str, ServiceName] = {"opencode-zen": "opencode", "opencode-go": "opencode-go"}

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


def opencode_models(provider: str) -> list[str]:
    """List the current chat models for one OpenCode service."""
    service = OPENCODE_SERVICES[provider]
    return [f"{provider}:{name}" for name in MODEL_REGISTRIES[service]]
