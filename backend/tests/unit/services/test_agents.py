import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.conversation import Conversation

from app.entities.agents import AgentConversation, AgentEnvironment, AgentRun
from app.entities.repositories import Repository
from app.entities.users import User
from app.exceptions import ConflictError, InvalidInputError
from app.schemas.agents import RunCreate
from app.services.agents import AgentService
from app.services.authorization import AuthorizationService

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


@pytest.fixture
def service(fake_stores: FakeStores) -> AgentService:
    return AgentService(
        fake_stores.agent_conversations,
        fake_stores.agent_runs,
        fake_stores.conversations,
        fake_stores.agent_credentials,
        fake_stores.agent_invocations,
        fake_stores.cache,
        workspaces=fake_stores.agent_environments,
        repositories=fake_stores.repository,
        authorization=AuthorizationService(
            fake_stores.authorization, fake_stores.repository, fake_stores.organizations, fake_stores.users
        ),
    )


async def test_list_environments_resolves_shared_repositories_once(
    service: AgentService, fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    user = next(iter(fake_stores.users.items.values()))
    first = Repository(id=uuid.uuid4(), name="one", owner_id=user.id)
    second = Repository(id=uuid.uuid4(), name="two", owner_id=user.id)
    fake_stores.repository.persist(first)
    fake_stores.repository.persist(second)
    for name, owner, members in [
        ("both", user.id, [second.id, first.id]),
        ("shared", user.id, [first.id]),
        ("empty", user.id, []),
        ("private", uuid.uuid4(), [second.id]),
    ]:
        environment = AgentEnvironment(id=uuid.uuid4(), name=name, user_id=owner, setup_script="", instructions="")
        fake_stores.agent_environments.seed(environment, members)
    lookup = mocker.spy(fake_stores.repository, "get_by_ids")

    views = await service.list_environments(user)

    lookup.assert_awaited_once_with([second.id, first.id])
    assert {view.name: view.repositories for view in views} == {
        "both": [f"{user.name}/two", f"{user.name}/one"],
        "shared": [f"{user.name}/one"],
        "empty": [],
    }


@pytest.mark.parametrize("model", ["openai:gpt-4.1-mini", "opencode-zen:missing"])
async def test_submit_rejects_models_that_are_not_available(
    mocker: MockerFixture, fake_stores: FakeStores, service: AgentService, model: str
) -> None:
    mocker.patch(
        "app.services.agents.available_models",
        new=mocker.AsyncMock(return_value=["ollama:test"]),
    )
    user = User(id=uuid.uuid4())
    await fake_stores.agent_credentials.save(user.id, "opencode-zen", "Zen", "test-key")
    conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title="Hello")
    fake_stores.agent_conversations.seed(conversation)

    with pytest.raises(InvalidInputError, match="Model is not configured"):
        await service.submit(
            conversation.id,
            RunCreate(request_id=uuid.uuid4(), prompt="Hello", model=model),
            user,
        )

    assert fake_stores.agent_runs.items == {}


async def test_submit_durably_enqueues_an_ollama_run(
    mocker: MockerFixture, fake_stores: FakeStores, service: AgentService
) -> None:
    mocker.patch(
        "app.services.agents.available_models",
        new=mocker.AsyncMock(return_value=["ollama:test"]),
    )
    user = User(id=uuid.uuid4())
    conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title="Hello")
    fake_stores.agent_conversations.seed(conversation)
    body = RunCreate(request_id=uuid.uuid4(), prompt="Hi", model="ollama:test", reasoning_effort="low")

    result = await service.submit(conversation.id, body, user)

    assert result.invocation_id == f"invocation-{result.id}"
    assert result.reasoning_effort == "low"
    assert fake_stores.agent_runs.items[result.id] is result
    assert fake_stores.agent_invocations.submissions[result.id] == result.invocation_id


async def test_failed_invocation_marks_the_run_failed(
    mocker: MockerFixture, fake_stores: FakeStores, service: AgentService
) -> None:
    mocker.patch(
        "app.services.agents.available_models",
        new=mocker.AsyncMock(return_value=["ollama:test"]),
    )
    user = User(id=uuid.uuid4())
    conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title="Hello")
    fake_stores.agent_conversations.seed(conversation)
    mocker.patch.object(fake_stores.agent_invocations, "submit", side_effect=RuntimeError("offline"))

    with pytest.raises(RuntimeError, match="offline"):
        await service.submit(
            conversation.id,
            RunCreate(request_id=uuid.uuid4(), prompt="Hi", model="ollama:test"),
            user,
        )

    agent_run = next(iter(fake_stores.agent_runs.items.values()))
    assert agent_run.status == "failed"
    assert agent_run.error == "RuntimeError"


async def test_cancel_pending_run_marks_it_cancelled(fake_stores: FakeStores, service: AgentService) -> None:
    user = User(id=uuid.uuid4())
    conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title="Pending")
    fake_stores.agent_conversations.seed(conversation)
    agent_run = AgentRun(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        request_id=str(uuid.uuid4()),
        model="ollama:test",
        prompt="Wait",
        status="pending",
    )
    await fake_stores.agent_runs.add(agent_run)

    result = await service.cancel_pending_run(agent_run)

    assert result.status == "cancelled"
    assert result.error == "RunCancelled"
    assert fake_stores.agent_runs.items[agent_run.id].status == "cancelled"


async def test_delete_conversation_removes_messages_and_conversation(
    fake_stores: FakeStores, service: AgentService
) -> None:
    user = User(id=uuid.uuid4())
    conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title="Delete me")
    fake_stores.agent_conversations.seed(conversation)
    messages = fake_stores.conversations
    stored = Conversation(conversation_id=str(conversation.id))
    await messages.save(stored, scope=str(user.id))

    await service.delete_conversation(conversation.id, user)

    assert await messages.load(str(conversation.id), scope=str(user.id)) is None
    assert fake_stores.agent_conversations.deleted == [conversation]


async def test_models_uses_the_injected_cache(
    mocker: MockerFixture, fake_stores: FakeStores, service: AgentService
) -> None:
    available = mocker.patch(
        "app.services.agents.available_models",
        new=mocker.AsyncMock(return_value=["opencode-zen:gpt-5.5"]),
    )
    user = User(id=uuid.uuid4())

    assert await service.models(user) == ["opencode-zen:gpt-5.5"]

    available.assert_awaited_once_with(user.id, fake_stores.agent_credentials, fake_stores.cache)


async def test_delete_conversation_waits_for_active_run(fake_stores: FakeStores, service: AgentService) -> None:
    user = User(id=uuid.uuid4())
    conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title="Active")
    fake_stores.agent_conversations.seed(conversation)
    fake_stores.agent_runs.active[conversation.id] = AgentRun(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        request_id=str(uuid.uuid4()),
        model="ollama:test",
        prompt="Work",
    )

    with pytest.raises(ConflictError, match="active run"):
        await service.delete_conversation(conversation.id, user)

    assert fake_stores.agent_conversations.deleted == []
