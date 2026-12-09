from typing import TYPE_CHECKING

from pydantic_ai.models.test import TestModel
from vercel.sandbox import SandboxClient

from app.agents.setup import SetupAgentDeps, create_setup_agent
from app.sandboxes.vercel import VercelSandbox

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


def test_setup_agent_uses_setup_deps_without_forge_access(mocker: MockerFixture, fake_stores: FakeStores) -> None:
    client = mocker.create_autospec(SandboxClient, instance=True)
    deps = SetupAgentDeps(blobs=fake_stores.blob, sandbox=VercelSandbox(client=client))

    agent = create_setup_agent(deps, TestModel())

    assert agent.deps_type is SetupAgentDeps
    client.get_or_create_sandbox.assert_not_awaited()
