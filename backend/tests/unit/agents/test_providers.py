from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.exceptions import UserError
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIResponsesModel

from app._vendor.pydantic_ai_opencode import registry
from app.agents.providers import available_models, resolve_model
from app.config import settings
from tests.unit.utils.fakes import FakeAgentCredentialStore, FakeCacheClient

if TYPE_CHECKING:
    from respx import Router


@pytest.fixture(autouse=True)
def _disable_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "AGENTS_OLLAMA_BASE_URL", None)


def catalog(*models: tuple[str, str]) -> dict[str, object]:
    return {
        "object": "list",
        "data": [
            {
                "id": model_id,
                "type": "chat",
                "recommended_api": recommended_api,
                "api": {recommended_api: {}},
            }
            for model_id, recommended_api in models
        ],
    }


async def test_resolve_model_uses_the_configured_ollama_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "AGENTS_OLLAMA_BASE_URL", "http://ollama.example.test/v1")

    model = await resolve_model("ollama:test-model")

    assert isinstance(model, OllamaModel)
    assert model.model_name == "test-model"


async def test_resolve_model_uses_the_account_opencode_key(httpx2_mock: Router) -> None:
    httpx2_mock.get(registry.CATALOG_URLS["opencode"]).respond(json=catalog(("gpt-5.5", "responses")))

    model = await resolve_model("opencode-zen:gpt-5.5", secret="test-key")

    assert isinstance(model, OpenAIResponsesModel)
    assert model.model_name == "gpt-5.5"


@pytest.mark.parametrize("identifier", ["openai:gpt-4.1", "ollama", "ollama:"])
async def test_resolve_model_rejects_unsupported_identifiers(identifier: str) -> None:
    with pytest.raises(UserError):
        await resolve_model(identifier)


async def test_available_models_discovers_configured_ollama_models(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[float] = []
    monkeypatch.setattr(settings, "AGENTS_OLLAMA_BASE_URL", "http://ollama.example.test/v1")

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

    assert await available_models(user_id, credentials, FakeCacheClient()) == ["ollama:one", "ollama:two"]
    assert requests == [5.0]


async def test_available_models_includes_configured_opencode_catalogs(httpx2_mock: Router) -> None:
    httpx2_mock.get(registry.CATALOG_URLS["opencode"]).respond(
        json=catalog(("gpt-5.5", "responses"), ("claude-sonnet-5", "messages"))
    )
    user_id = uuid.uuid4()
    credentials = FakeAgentCredentialStore()
    await credentials.save(user_id, "opencode-zen", "Zen", "test-key")

    models = await available_models(user_id, credentials, FakeCacheClient())

    assert models == ["opencode-zen:gpt-5.5", "opencode-zen:claude-sonnet-5"]
    assert not any(model.startswith("ollama:") for model in models)


async def test_available_models_shares_the_opencode_catalog_cache(httpx2_mock: Router) -> None:
    route = httpx2_mock.get(registry.CATALOG_URLS["opencode"]).respond(
        json=catalog(("gpt-5.5", "responses"), ("claude-sonnet-5", "messages"))
    )
    credentials = FakeAgentCredentialStore()
    cache = FakeCacheClient()
    first_user = uuid.uuid4()
    second_user = uuid.uuid4()
    await credentials.save(first_user, "opencode-zen", "Zen", "test-key")
    await credentials.save(second_user, "opencode-zen", "Zen", "other-key")

    first = await available_models(first_user, credentials, cache)
    second = await available_models(second_user, credentials, cache)

    assert first == second == ["opencode-zen:gpt-5.5", "opencode-zen:claude-sonnet-5"]
    assert route.call_count == 1
