"""Configured Ollama chat identifiers shared by discovery and execution."""

from app.config import settings


def available_models() -> list[str]:
    """List administrator-configured Ollama models in stable order."""
    return list(dict.fromkeys(model for model in settings.AGENTS_MODELS if model.startswith("ollama:")))
