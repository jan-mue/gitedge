"""Ollama-only model resolution for agent chat."""

import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from pydantic_ai.exceptions import UserError
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider

from app.config import settings

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from pydantic_ai.models import Model

DISCOVERY_TIMEOUT = 5.0


async def available_models() -> list[str]:
    """Discover the models served by the configured Ollama endpoint."""
    async with OllamaProvider(
        base_url=settings.AGENTS_OLLAMA_BASE_URL,
        api_key=os.environ.get("GITEDGE_OLLAMA_API_KEY"),
    ) as provider:
        response = await provider.client.models.list(timeout=DISCOVERY_TIMEOUT)
    return [f"ollama:{model.id}" for model in response.data if model.id]


def resolve_model(identifier: str) -> Model:
    """Resolve a configured Ollama identifier without accepting browser-supplied URLs."""
    provider, separator, model = identifier.partition(":")
    if provider != "ollama" or not separator or not model:
        raise UserError("Only Ollama models are supported")
    return OllamaModel(
        model,
        provider=OllamaProvider(
            base_url=settings.AGENTS_OLLAMA_BASE_URL,
            api_key=os.environ.get("GITEDGE_OLLAMA_API_KEY"),
        ),
    )


@asynccontextmanager
async def chat_model(identifier: str) -> AsyncGenerator[Model]:
    """Keep the model's HTTP transport local to the executing handler."""
    async with resolve_model(identifier) as model:
        yield model
