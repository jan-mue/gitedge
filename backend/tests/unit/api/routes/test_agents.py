from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from pytest_mock import MockerFixture


def test_model_discovery_lists_ollama_models(
    client: TestClient, superuser_token_headers: dict[str, str], mocker: MockerFixture
) -> None:
    mocker.patch(
        "app.api.routes.agents.available_models",
        new=mocker.AsyncMock(return_value=["ollama:local"]),
    )
    response = client.get(f"{settings.API_V1_STR}/agents/models", headers=superuser_token_headers)
    assert response.status_code == 200
    assert response.json() == ["ollama:local"]
