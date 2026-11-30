import uuid
from typing import TYPE_CHECKING

from app.agents.main import notify_terminal_run
from app.entities.activity import ActivityKind, ActivityTargetType
from app.entities.agents import AgentConversation, AgentRun
from app.services.notifications import NotificationService, activity_url
from tests.unit.utils.fakes import FakeEmailClient

if TYPE_CHECKING:
    from tests.unit.utils.fakes import FakeStores


async def test_terminal_agent_run_uses_the_shared_notification_inbox(fake_stores: FakeStores) -> None:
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

    await notify_terminal_run(
        fake_stores.activity,
        notifications,
        fake_stores.agent_events,
        fake_stores.users,
        run,
        conversation,
        failed=False,
    )
    await notify_terminal_run(
        fake_stores.activity,
        notifications,
        fake_stores.agent_events,
        fake_stores.users,
        run,
        conversation,
        failed=False,
    )

    entries = list(fake_stores.notifications.items.values())
    assert len(entries) == 1
    notification = entries[0]
    activity = fake_stores.activity.items[notification.activity_id]
    assert notification.user_id == user.id
    assert notification.reason == "agent"
    assert notification.category == "agent"
    assert activity.repo_id is None
    assert activity.kind == ActivityKind.AGENT_RUN_COMPLETED
    assert activity.target_type == ActivityTargetType.AGENT_CONVERSATION
    assert activity.target_id == conversation.id
    assert activity_url(activity) == f"/agents?conversation={conversation.id}"


async def test_watched_agent_run_skips_notification(fake_stores: FakeStores) -> None:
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

    await notify_terminal_run(
        fake_stores.activity,
        notifications,
        fake_stores.agent_events,
        fake_stores.users,
        run,
        conversation,
        failed=False,
    )

    assert fake_stores.notifications.items == {}
    assert fake_stores.activity.items == {}
    await fake_stores.agent_events.unwatch(str(run.id), "browser")
