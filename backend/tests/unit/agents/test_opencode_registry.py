from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel

from app._vendor.pydantic_ai_opencode import opencode_model, registry

if TYPE_CHECKING:
    from pydantic import JsonValue
    from pydantic_ai.models import Model
    from respx import Router


def catalog() -> dict[str, JsonValue]:
    return {
        "object": "list",
        "data": [
            {"id": "chat-model", "type": "chat", "recommended_api": "chat-completions"},
            {"id": "responses-model", "type": "chat", "recommended_api": "responses"},
            {"id": "messages-model", "type": "chat", "recommended_api": "messages"},
            {"id": "gemini-model", "type": "chat", "recommended_api": "interactions"},
            {"id": "embedding-model", "type": "embedding", "recommended_api": "embeddings"},
        ],
    }


async def test_list_model_info_fetches_and_filters_chat_models(httpx2_mock: Router) -> None:
    httpx2_mock.get(registry.CATALOG_URLS["opencode-go"]).respond(json=catalog())

    models = await registry.list_model_info("opencode-go")

    assert [(model.name, model.wire) for model in models] == [
        ("chat-model", "chat"),
        ("responses-model", "responses"),
        ("messages-model", "messages"),
        ("gemini-model", "google"),
    ]


async def test_model_info_uses_the_remote_recommended_api(httpx2_mock: Router) -> None:
    httpx2_mock.get(registry.CATALOG_URLS["opencode"]).respond(json=catalog())

    info = await registry.model_info("opencode/responses-model")

    assert info.id == "opencode/responses-model"
    assert info.service == "opencode"
    assert info.name == "responses-model"
    assert info.wire == "responses"


async def test_model_info_rejects_models_missing_from_the_catalog(httpx2_mock: Router) -> None:
    httpx2_mock.get(registry.CATALOG_URLS["opencode"]).respond(json=catalog())

    with pytest.raises(ValueError, match="Unknown model 'removed-model'"):
        await registry.model_info("opencode/removed-model")


@pytest.mark.parametrize(
    ("model_id", "model_type"),
    [
        ("chat-model", OpenAIChatModel),
        ("responses-model", OpenAIResponsesModel),
        ("messages-model", AnthropicModel),
        ("gemini-model", GoogleModel),
    ],
)
async def test_opencode_model_routes_from_the_remote_catalog(
    httpx2_mock: Router, model_id: str, model_type: type[Model]
) -> None:
    httpx2_mock.get(registry.CATALOG_URLS["opencode"]).respond(json=catalog())

    model = await opencode_model(f"opencode/{model_id}", api_key="test-key")

    assert isinstance(model, model_type)
