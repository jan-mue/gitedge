import json
import uuid
from typing import TYPE_CHECKING, cast

import pytest

from app.entities.activity import ActivityKind, ActivityTargetType
from app.entities.agents import AgentConversation, AgentEnvironment, AgentRun
from app.services.agent_runner import AgentRunnerService
from app.services.notifications import NotificationService, activity_url
from tests.unit.utils.fakes import FakeEmailClient

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pytest_mock import MockerFixture

    from app.clients.agent_conversations import PostgresConversationStore
    from tests.unit.utils.fakes import FakeStores


def runner(fake_stores: FakeStores, notifications: NotificationService, mocker: MockerFixture) -> AgentRunnerService:
    return AgentRunnerService(
        conversations=fake_stores.agent_conversations,
        runs=fake_stores.agent_runs,
        conversation_store=cast("PostgresConversationStore", fake_stores.conversations),
        environments=fake_stores.agent_environments,
        users=fake_stores.users,
        repositories=mocker.Mock(),
        authorization=mocker.Mock(),
        activities=fake_stores.activity,
        notifications=notifications,
        streams=fake_stores.agent_events,
        blobs=fake_stores.blob,
        sandbox=mocker.Mock(),
        agent_factory=mocker.Mock(),
    )


async def test_terminal_agent_run_uses_the_shared_notification_inbox(
    fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    user = next(iter(fake_stores.users.items.values()))
    conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title="Investigate")
    fake_stores.agent_conversations.seed(conversation)
    run = AgentRun(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        request_id=str(uuid.uuid4()),
        model="ollama:test",
        prompt="Find the failing test",
        status="completed",
    )
    await fake_stores.agent_runs.add(run)
    notifications = NotificationService(fake_stores.notifications, None, FakeEmailClient(), None, None)

    service = runner(fake_stores, notifications, mocker)
    await service.notify_terminal_run(run, conversation, failed=False)
    await service.notify_terminal_run(run, conversation, failed=False)

    entries = list(fake_stores.notifications.items.values())
    assert len(entries) == 1
    notification = entries[0]
    activity = fake_stores.activity.items[notification.activity_id]
    assert notification.user_id == user.id
    assert notification.reason == "agent"
    assert notification.category == "agent"
    assert activity.repo_id is None
    assert activity.kind == ActivityKind.AGENT_RUN_COMPLETED
    assert activity.title == "Find the failing test"
    assert activity.target_type == ActivityTargetType.AGENT_CONVERSATION
    assert activity.target_id == conversation.id
    assert activity_url(activity) == f"/agents?conversation={conversation.id}"


async def test_watched_agent_run_skips_notification(fake_stores: FakeStores, mocker: MockerFixture) -> None:
    user = next(iter(fake_stores.users.items.values()))
    conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title="Watched")
    fake_stores.agent_conversations.seed(conversation)
    run = AgentRun(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        request_id=str(uuid.uuid4()),
        model="ollama:test",
        prompt="Stay live",
        status="completed",
    )
    await fake_stores.agent_runs.add(run)
    await fake_stores.agent_events.watch(str(run.id), "browser")
    notifications = NotificationService(fake_stores.notifications, None, FakeEmailClient(), None, None)

    service = runner(fake_stores, notifications, mocker)
    await service.notify_terminal_run(run, conversation, failed=False)

    assert fake_stores.notifications.items == {}
    assert fake_stores.activity.items == {}
    await fake_stores.agent_events.unwatch(str(run.id), "browser")


@pytest.mark.parametrize(
    ("cancelled", "status", "code"), [(True, "cancelled", "RunCancelled"), (False, "failed", "TerminalError")]
)
async def test_preflight_failure_ends_run_and_stream_without_starting_agent(
    fake_stores: FakeStores, mocker: MockerFixture, cancelled: bool, status: str, code: str
) -> None:
    user = next(iter(fake_stores.users.items.values()))
    environment = AgentEnvironment(id=uuid.uuid4(), user_id=user.id, name="Test", instructions="", setup_script="")
    conversation = AgentConversation(
        id=uuid.uuid4(), user_id=user.id, environment_id=environment.id, kind="setup", title="Test"
    )
    fake_stores.agent_conversations.seed(conversation)
    run = AgentRun(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        request_id=str(uuid.uuid4()),
        model="ollama:test",
        reasoning_effort="low",
        prompt="Hello",
        status="pending",
    )
    await fake_stores.agent_runs.add(run)
    if cancelled:
        fake_stores.agent_environments.seed(environment)
        await fake_stores.agent_events.cancel(str(run.id))

    async def execute(_name: str, callback: Callable[[], Awaitable[object]], _options: object) -> object:
        return await callback()

    ctx = mocker.Mock()
    ctx.run_typed = mocker.AsyncMock(side_effect=execute)
    service = runner(fake_stores, mocker.Mock(), mocker)
    assert await service.run(ctx, str(run.id)) == str(run.id)
    assert run.status == status
    assert run.error == code
    assert await fake_stores.agent_runs.active_run(conversation.id) is None
    events = await fake_stores.agent_events.history(str(run.id))
    assert len(events) == 1
    assert json.loads(events[0])["code"] == code
    assert fake_stores.activity.items == {}
