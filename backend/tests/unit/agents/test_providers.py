from types import SimpleNamespace

import pytest
from pydantic_ai.exceptions import UserError
from pydantic_ai.models.ollama import OllamaModel

from app.agents.providers import available_models, resolve_model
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


async def test_available_models_discovers_ollama_models(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[float] = []

    class FakeModels:
        async def list(self, **kwargs: object) -> SimpleNamespace:
            timeout = kwargs.get("timeout")
            assert isinstance(timeout, float)
            requests.append(timeout)
            return SimpleNamespace(data=[SimpleNamespace(id="one"), SimpleNamespace(id="two")])

    class FakeProvider:
        def __init__(self, **_kwargs: object) -> None:
            self.client = SimpleNamespace(models=FakeModels())

        async def __aenter__(self) -> FakeProvider:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

    monkeypatch.setattr("app.agents.providers.OllamaProvider", FakeProvider)
    assert await available_models() == ["ollama:one", "ollama:two"]
    assert requests == [5.0]
