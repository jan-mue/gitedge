import uuid
from typing import TYPE_CHECKING

from pydantic_ai.models.test import TestModel
from vercel.sandbox import SandboxClient

from app.agents.coding import AgentForgeScope, CodingAgentDeps, create_coding_agent
from app.sandboxes.vercel import VercelSandbox

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


def test_coding_agent_uses_coding_deps_and_required_forge_scope(mocker: MockerFixture, fake_stores: FakeStores) -> None:
    client = mocker.create_autospec(SandboxClient, instance=True)
    scope = AgentForgeScope(user_id=uuid.uuid4(), conversation_id=uuid.uuid4(), repository_ids=(uuid.uuid4(),))
    deps = CodingAgentDeps(
        blobs=fake_stores.blob,
        sandbox=VercelSandbox(client=client),
        forge=mocker.Mock(),
        forge_scope=scope,
    )

    agent = create_coding_agent(deps, TestModel())

    assert agent.deps_type is CodingAgentDeps
    assert deps.forge_scope is scope
    client.get_or_create_sandbox.assert_not_awaited()
