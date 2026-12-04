import uuid
from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


def test_model_discovery_lists_ollama_models(
    client: TestClient, superuser_token_headers: dict[str, str], mocker: MockerFixture
) -> None:
    mocker.patch(
        "app.services.agents.available_models",
        new=mocker.AsyncMock(return_value=["ollama:local"]),
    )
    response = client.get(f"{settings.API_V1_STR}/agents/models", headers=superuser_token_headers)
    assert response.status_code == 200
    assert response.json() == ["ollama:local"]


def test_create_and_list_conversations(
    client: TestClient, superuser_token_headers: dict[str, str], fake_stores: FakeStores
) -> None:
    response = client.post(
        f"{settings.API_V1_STR}/agents/conversations",
        json={"title": "Hello"},
        headers=superuser_token_headers,
    )
    assert response.status_code == 201
    conversation = response.json()
    assert conversation["title"] == "Hello"
    assert uuid.UUID(conversation["id"]) in fake_stores.agent_conversations.items

    response = client.get(f"{settings.API_V1_STR}/agents/conversations", headers=superuser_token_headers)
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [conversation["id"]]


def test_update_and_delete_conversation(
    client: TestClient, superuser_token_headers: dict[str, str], fake_stores: FakeStores
) -> None:
    created = client.post(
        f"{settings.API_V1_STR}/agents/conversations",
        json={"title": "Hello"},
        headers=superuser_token_headers,
    ).json()

    response = client.patch(
        f"{settings.API_V1_STR}/agents/conversations/{created['id']}",
        json={"title": "Renamed", "pinned": True},
        headers=superuser_token_headers,
    )
    assert response.status_code == 200
    assert response.json()["title"] == "Renamed"
    assert response.json()["pinned"] is True

    response = client.delete(
        f"{settings.API_V1_STR}/agents/conversations/{created['id']}", headers=superuser_token_headers
    )
    assert response.status_code == 204
    assert uuid.UUID(created["id"]) not in fake_stores.agent_conversations.items
    assert len(fake_stores.agent_conversations.deleted) == 1


def test_submit_and_list_conversation_runs(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    fake_stores: FakeStores,
    mocker: MockerFixture,
) -> None:
    mocker.patch(
        "app.services.agents.available_models",
        new=mocker.AsyncMock(return_value=["ollama:test"]),
    )
    created = client.post(
        f"{settings.API_V1_STR}/agents/conversations",
        json={"title": "Run"},
        headers=superuser_token_headers,
    ).json()
    request_id = str(uuid.uuid4())

    response = client.post(
        f"{settings.API_V1_STR}/agents/conversations/{created['id']}/runs",
        json={"request_id": request_id, "prompt": "Hi", "model": "ollama:test", "reasoning_effort": "low"},
        headers=superuser_token_headers,
    )
    assert response.status_code == 202
    run = response.json()
    assert run["conversation_id"] == created["id"]
    assert run["status"] == "pending"
    assert run["reasoning_effort"] == "low"
    assert run["invocation_id"] == f"invocation-{run['id']}"
    assert uuid.UUID(run["id"]) in fake_stores.agent_runs.items
    assert uuid.UUID(run["id"]) in fake_stores.agent_invocations.submissions

    response = client.get(
        f"{settings.API_V1_STR}/agents/conversations/{created['id']}/runs",
        headers=superuser_token_headers,
    )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [run["id"]]


def test_empty_conversation_messages(client: TestClient, superuser_token_headers: dict[str, str]) -> None:
    created = client.post(
        f"{settings.API_V1_STR}/agents/conversations",
        json={"title": "Empty"},
        headers=superuser_token_headers,
    ).json()

    response = client.get(
        f"{settings.API_V1_STR}/agents/conversations/{created['id']}/messages",
        headers=superuser_token_headers,
    )
    assert response.status_code == 200
    assert response.json() == []


def test_provider_and_credential_settings(
    client: TestClient, superuser_token_headers: dict[str, str], fake_stores: FakeStores
) -> None:
    providers = client.get(f"{settings.API_V1_STR}/agents/providers", headers=superuser_token_headers)
    assert providers.status_code == 200
    assert {item["provider"] for item in providers.json()} == {"ollama", "opencode-zen", "opencode-go"}

    saved = client.put(
        f"{settings.API_V1_STR}/agents/credentials/ollama",
        json={"label": "Local Ollama", "base_url": "http://localhost:11434/v1"},
        headers=superuser_token_headers,
    )
    assert saved.status_code == 200
    assert saved.json() == {
        "provider": "ollama",
        "label": "Local Ollama",
        "base_url": "http://localhost:11434/v1",
    }

    listed = client.get(f"{settings.API_V1_STR}/agents/credentials", headers=superuser_token_headers)
    assert listed.status_code == 200
    assert listed.json() == [saved.json()]

    removed = client.delete(f"{settings.API_V1_STR}/agents/credentials/ollama", headers=superuser_token_headers)
    assert removed.status_code == 204
    assert fake_stores.agent_credentials.items == {}
