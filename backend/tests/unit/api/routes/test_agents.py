from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:
    import pytest
    from fastapi.testclient import TestClient


def test_model_discovery_lists_only_configured_ollama_models(
    client: TestClient, superuser_token_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "AGENTS_MODELS", ["ollama:local", "openai:gpt-4.1", "ollama:local"])
    response = client.get(f"{settings.API_V1_STR}/agents/models", headers=superuser_token_headers)
    assert response.status_code == 200
    assert response.json() == ["ollama:local"]
