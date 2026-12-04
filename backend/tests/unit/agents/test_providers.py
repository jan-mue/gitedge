import uuid
from types import SimpleNamespace

import pytest
from pydantic_ai.exceptions import UserError
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIResponsesModel

from app.agents.providers import available_models, resolve_model
from tests.unit.utils.fakes import FakeAgentCredentialStore


def test_resolve_model_uses_the_account_ollama_transport() -> None:
    model = resolve_model("ollama:test-model", base_url="http://ollama.example.test/v1")

    assert isinstance(model, OllamaModel)
    assert model.model_name == "test-model"


def test_resolve_model_uses_the_account_opencode_key() -> None:
    model = resolve_model("opencode-zen:gpt-5.5", secret="test-key")

    assert isinstance(model, OpenAIResponsesModel)
    assert model.model_name == "gpt-5.5"


@pytest.mark.parametrize("identifier", ["openai:gpt-4.1", "ollama", "ollama:"])
def test_resolve_model_rejects_unsupported_identifiers(identifier: str) -> None:
    with pytest.raises(UserError):
        resolve_model(identifier, base_url="http://ollama.example.test/v1")


async def test_available_models_discovers_account_ollama_models(monkeypatch: pytest.MonkeyPatch) -> None:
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
    user_id = uuid.uuid4()
    credentials = FakeAgentCredentialStore()
    await credentials.save(user_id, "ollama", "Local", None, "http://ollama.example.test/v1")

    assert await available_models(user_id, credentials) == ["ollama:one", "ollama:two"]
    assert requests == [5.0]


async def test_available_models_includes_configured_opencode_catalogs() -> None:
    user_id = uuid.uuid4()
    credentials = FakeAgentCredentialStore()
    await credentials.save(user_id, "opencode-zen", "Zen", "test-key", None)

    models = await available_models(user_id, credentials)

    assert "opencode-zen:gpt-5.5" in models
    assert not any(model.startswith("ollama:") for model in models)
