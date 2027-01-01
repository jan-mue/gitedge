import uuid
from typing import TYPE_CHECKING

from pydantic import HttpUrl
from pydantic_ai.models.test import TestModel
from pydantic_ai_harness.shell import Shell
from vercel.sandbox import SandboxClient

from app.agents.coding import CodingAgentDeps, create_coding_agent
from app.agents.gitedge import GitEdge
from app.config import settings
from app.entities.repositories import Repository
from app.sandboxes.vercel import VercelSandbox
from app.schemas.agent_git import AgentGitToken
from app.services.agent_collaboration import GitEdgeScope

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


async def test_coding_agent_configures_a_distinct_git_header_per_repository(
    mocker: MockerFixture, fake_stores: FakeStores
) -> None:
    mocker.patch.object(settings, "AGENTS_GIT_BASE_URL", HttpUrl("https://example.org"))
    user = next(iter(fake_stores.users.items.values()))
    ids = []
    for name in ("one", "two"):
        repo = Repository(name=name, owner_id=user.id)
        fake_stores.repository.persist(repo)
        ids.append(repo.id)
    repositories = await fake_stores.repository.get_by_ids(ids)
    client = mocker.create_autospec(SandboxClient, instance=True)
    scope = GitEdgeScope(user_id=user.id, conversation_id=uuid.uuid4(), repository_ids=tuple(ids))
    deps = CodingAgentDeps(
        sandbox=VercelSandbox(client=client),
        gitedge=GitEdge(service=mocker.Mock(), scope=scope),
    )

    agent = create_coding_agent(deps, TestModel(), repositories)
    shell = next(item for item in agent.root_capability.capabilities if isinstance(item, Shell))
    assert shell.env
    assert shell.secret_env
    assert shell.env["GIT_CONFIG_COUNT"] == "2"
    assert "gitedge_git_" not in repr(shell)
    for index, repo in enumerate(repositories):
        assert (
            shell.env[f"GIT_CONFIG_KEY_{index}"] == f"http.https://example.org/{user.name}/{repo.name}.git.extraHeader"
        )
        header = shell.secret_env[f"GIT_CONFIG_VALUE_{index}"]
        assert AgentGitToken.decode(header.removeprefix("Authorization: Bearer ")) == AgentGitToken(
            user_id=scope.user_id, repository_id=repo.id, write=True
        )

    assert agent.deps_type is CodingAgentDeps
    assert deps.gitedge.scope is scope
    client.get_or_create_sandbox.assert_not_awaited()
