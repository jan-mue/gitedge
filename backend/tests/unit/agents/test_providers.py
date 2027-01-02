from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
import restate
from pydantic_ai.exceptions import UserError
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIResponsesModel

from app._vendor.pydantic_ai_opencode import registry
from app.agents.providers import available_models, resolve_model
from app.config import settings
from tests.unit.utils.fakes import FakeAgentCredentialStore, FakeCacheClient

if TYPE_CHECKING:
    from pydantic import JsonValue
    from pytest_mock import MockerFixture
    from respx import Router


@pytest.fixture(autouse=True)
def _disable_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "AGENTS_OLLAMA_BASE_URL", None)


def catalog(*models: tuple[str, str]) -> dict[str, JsonValue]:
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


async def test_resolve_model_turns_catalog_http_errors_into_terminal_errors(httpx2_mock: Router) -> None:
    httpx2_mock.get(registry.CATALOG_URLS["opencode"]).respond(status_code=503)

    with pytest.raises(restate.TerminalError):
        await resolve_model("opencode-zen:gpt-5.5", secret="test-key")


async def test_resolve_model_turns_missing_catalog_models_into_terminal_errors(httpx2_mock: Router) -> None:
    httpx2_mock.get(registry.CATALOG_URLS["opencode"]).respond(json=catalog(("gpt-5.5", "responses")))

    with pytest.raises(restate.TerminalError):
        await resolve_model("opencode-zen:removed-model", secret="test-key")


async def test_resolve_model_does_not_hide_unrelated_value_errors(mocker: MockerFixture) -> None:
    mocker.patch("app.agents.providers.opencode_model", new=mocker.AsyncMock(side_effect=ValueError("bug")))

    with pytest.raises(ValueError, match="bug"):
        await resolve_model("opencode-zen:gpt-5.5", secret="test-key")


@pytest.mark.parametrize("identifier", ["openai:gpt-4.1", "ollama", "ollama:"])
async def test_resolve_model_rejects_unsupported_identifiers(identifier: str) -> None:
    with pytest.raises(UserError):
        await resolve_model(identifier)


async def test_available_models_hides_ollama_embedding_models(
    httpx2_mock: Router, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "AGENTS_OLLAMA_BASE_URL", "http://ollama.example.test/v1")
    httpx2_mock.get("http://ollama.example.test/api/tags").respond(
        json={
            "models": [
                {"name": "chat", "capabilities": ["completion", "tools"]},
                {"name": "embed", "capabilities": ["embedding"]},
                {"name": "legacy"},
            ]
        }
    )
    user_id = uuid.uuid4()
    credentials = FakeAgentCredentialStore()

    assert await available_models(user_id, credentials, FakeCacheClient()) == ["ollama:chat", "ollama:legacy"]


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
