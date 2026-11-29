import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.conversation import Conversation
from pydantic_ai.conversation_store import InMemoryConversationStore

from app.entities.agents import AgentRun, AgentSession
from app.entities.users import User
from app.exceptions import ConflictError, InvalidInputError
from app.schemas.agents import RunCreate
from app.services.agents import AgentService

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


async def test_submit_rejects_models_that_are_not_available(mocker: MockerFixture) -> None:
    mocker.patch(
        "app.services.agents.available_models",
        new=mocker.AsyncMock(return_value=["ollama:test"]),
    )
    store = mocker.Mock()
    service = AgentService(store, InMemoryConversationStore(), mocker.Mock())
    session = mocker.Mock(id=uuid.uuid4(), archived=False)
    mocker.patch.object(service, "session", return_value=session)
    with pytest.raises(InvalidInputError, match="Model is not configured"):
        await service.submit(
            session.id,
            RunCreate(request_id=uuid.uuid4(), prompt="Hello", model="openai:gpt-4.1"),
            User(id=uuid.uuid4()),
        )
    store.request.assert_not_called()


async def test_submit_durably_enqueues_an_ollama_turn(mocker: MockerFixture) -> None:
    mocker.patch(
        "app.services.agents.available_models",
        new=mocker.AsyncMock(return_value=["ollama:test"]),
    )
    user = User(id=uuid.uuid4())
    store = mocker.Mock()
    store.request = mocker.AsyncMock(return_value=None)
    turn = AgentRun(id=uuid.uuid4(), session_id=uuid.uuid4(), request_id="request", model="ollama:test", prompt="Hi")
    store.create_run = mocker.AsyncMock(return_value=turn)
    store.save_run = mocker.AsyncMock()
    invocations = mocker.Mock()
    invocations.submit = mocker.AsyncMock(return_value="invocation")
    service = AgentService(store, InMemoryConversationStore(), invocations)
    session = mocker.Mock(id=turn.session_id, archived=False)
    mocker.patch.object(service, "session", return_value=session)
    body = RunCreate(request_id=uuid.uuid4(), prompt="Hi", model="ollama:test")

    result = await service.submit(session.id, body, user)

    assert result.invocation_id == "invocation"
    invocations.submit.assert_awaited_once_with(turn.id)
    store.save_run.assert_awaited_once_with(turn)


async def test_delete_session_removes_conversation_and_session(mocker: MockerFixture, fake_stores: FakeStores) -> None:
    user = User(id=uuid.uuid4())
    session = AgentSession(id=uuid.uuid4(), user_id=user.id, title="Delete me")
    fake_stores.agents.seed(session)
    conversations = InMemoryConversationStore()
    conversation = Conversation(conversation_id=str(session.id))
    await conversations.save(conversation, scope=str(user.id))
    service = AgentService(fake_stores.agents, conversations, mocker.Mock())

    await service.delete_session(session.id, user)

    assert await conversations.load(str(session.id), scope=str(user.id)) is None
    assert fake_stores.agents.deleted == [session]


async def test_delete_session_waits_for_active_run(mocker: MockerFixture, fake_stores: FakeStores) -> None:
    user = User(id=uuid.uuid4())
    session = AgentSession(id=uuid.uuid4(), user_id=user.id, title="Active")
    fake_stores.agents.seed(session)
    fake_stores.agents.active[session.id] = AgentRun(
        id=uuid.uuid4(), session_id=session.id, request_id=str(uuid.uuid4()), model="ollama:test", prompt="Work"
    )
    service = AgentService(fake_stores.agents, InMemoryConversationStore(), mocker.Mock())

    with pytest.raises(ConflictError, match="active run"):
        await service.delete_session(session.id, user)

    assert fake_stores.agents.deleted == []
