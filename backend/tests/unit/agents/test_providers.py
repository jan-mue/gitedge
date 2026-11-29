import pytest
from pydantic_ai.exceptions import UserError
from pydantic_ai.models.ollama import OllamaModel

from app.agents.catalog import available_models
from app.agents.providers import resolve_model
from app.config import settings


def test_resolve_model_uses_the_configured_ollama_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "AGENTS_OLLAMA_BASE_URL", "http://ollama.example.test/v1")
    model = resolve_model("ollama:test-model")
    assert isinstance(model, OllamaModel)
    assert model.model_name == "test-model"


@pytest.mark.parametrize("identifier", ["openai:gpt-4.1", "ollama", "ollama:"])
def test_resolve_model_rejects_non_ollama_identifiers(identifier: str) -> None:
    with pytest.raises(UserError, match="Only Ollama models are supported"):
        resolve_model(identifier)


def test_available_models_ignores_other_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "AGENTS_MODELS", ["ollama:one", "openai:two", "ollama:one"])
    assert available_models() == ["ollama:one"]
