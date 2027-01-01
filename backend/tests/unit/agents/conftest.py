from typing import TYPE_CHECKING, cast

import pytest

from app.services.agent_runner import AgentRunnerService
from app.services.notifications import NotificationService
from tests.unit.utils.fakes import FakeEmailClient

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from app.clients.agent_conversations import PostgresConversationStore
    from tests.unit.utils.fakes import FakeStores


@pytest.fixture
def agent_runner(fake_stores: FakeStores, mocker: MockerFixture) -> AgentRunnerService:
    return AgentRunnerService(
        conversations=fake_stores.agent_conversations,
        runs=fake_stores.agent_runs,
        conversation_store=cast("PostgresConversationStore", fake_stores.conversations),
        environments=fake_stores.agent_environments,
        users=fake_stores.users,
        repositories=mocker.Mock(),
        authorization=mocker.Mock(),
        activities=fake_stores.activity,
        notifications=NotificationService(fake_stores.notifications, None, FakeEmailClient(), None, None),
        streams=fake_stores.agent_events,
        sandbox=mocker.Mock(),
        agent_factory=mocker.Mock(),
    )
