"""Selected-repository authorization and durable forge publication behavior."""

import uuid
from typing import TYPE_CHECKING

import pytest

from app.agents.coding import AgentForgeScope
from app.clients.agent_repositories import SandboxGit
from app.clients.git.merges import GitMergeClient
from app.entities.repositories import Repository
from app.entities.users import User
from app.exceptions import InvalidInputError, PermissionDeniedError
from app.schemas.repositories import IssueCreate, IssueUpdate, PullRequestUpdate
from app.services.activity import ActivityService
from app.services.agent_forge import AgentForgeService
from app.services.authorization import AuthorizationService
from app.services.issues import IssueService
from app.services.pull_requests import PullRequestService
from app.services.repositories import RepositoryService

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


BRANCH = "docs/update-readme"


@pytest.fixture
def forge_scope(fake_stores: FakeStores) -> AgentForgeScope:
    user = User(name="owner", lower_name="owner", email="owner@example.com", hashed_password="unused")
    fake_stores.users.persist(user)
    repo = Repository(name="repo", owner_id=user.id)
    fake_stores.repository.persist(repo)
    return AgentForgeScope(user_id=user.id, conversation_id=uuid.uuid4(), repository_ids=(repo.id,))


@pytest.fixture
def forge(fake_stores: FakeStores, mocker: MockerFixture) -> AgentForgeService:
    authorization = AuthorizationService(
        fake_stores.authorization, fake_stores.repository, fake_stores.organizations, fake_stores.users
    )
    activity = mocker.create_autospec(ActivityService, instance=True)
    repositories = mocker.create_autospec(RepositoryService, instance=True)
    repositories.branch_heads.return_value = ("base", "head")
    pulls = PullRequestService(
        fake_stores.pull_requests,
        fake_stores.repository,
        repositories,
        activity,
        mocker.create_autospec(GitMergeClient, instance=True),
        authorization,
    )
    issues = IssueService(fake_stores.issues, fake_stores.repository, activity, authorization)
    return AgentForgeService(fake_stores.repository, fake_stores.users, authorization, pulls, issues)


@pytest.mark.parametrize("repository", ["repo", "/repo", "owner/", "owner/repo/extra"])
async def test_repository_names_must_have_exactly_one_owner_and_name(
    forge: AgentForgeService, forge_scope: AgentForgeScope, repository: str
) -> None:
    with pytest.raises(InvalidInputError, match="owner/name"):
        await forge.authorize(forge_scope, repository, "issues:write")


async def test_pull_uses_only_selected_repositories(
    forge: AgentForgeService, forge_scope: AgentForgeScope, fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    pull = mocker.patch.object(SandboxGit, "pull", return_value="Already up to date.")
    fake_stores.repository.persist(Repository(name="other", owner_id=forge_scope.user_id))
    with pytest.raises(PermissionDeniedError, match="not selected"):
        await forge.pull_branch(forge_scope, mocker.Mock(), "owner/other", "main")
    assert await forge.pull_branch(forge_scope, mocker.Mock(), "owner/repo", "main") == "Already up to date."
    pull.assert_awaited_once_with("main")


async def test_owned_but_unselected_repository_is_rejected_before_publication(
    forge: AgentForgeService, forge_scope: AgentForgeScope, fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    publication = mocker.patch.object(SandboxGit, "push")
    fake_stores.repository.persist(Repository(name="other", owner_id=forge_scope.user_id))
    with pytest.raises(PermissionDeniedError, match="not selected"):
        await forge.push_branch(forge_scope, mocker.Mock(), "owner/other", BRANCH)
    publication.assert_not_awaited()
    assert not fake_stores.pull_requests.items


async def test_inactive_account_cannot_create_an_issue(
    forge: AgentForgeService, forge_scope: AgentForgeScope, fake_stores: FakeStores
) -> None:
    user = await fake_stores.users.get(forge_scope.user_id)
    user.is_active = False
    with pytest.raises(PermissionDeniedError):
        await forge.create_issue(forge_scope, "owner/repo", IssueCreate(title="Issue"), "call")
    assert not fake_stores.issues.items


async def test_read_access_does_not_allow_publishing_git_changes(
    forge: AgentForgeService, forge_scope: AgentForgeScope, fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    publication = mocker.patch.object(SandboxGit, "push")
    reader = User(name="reader", lower_name="reader", email="reader@example.com", hashed_password="unused")
    fake_stores.users.persist(reader)
    scope = AgentForgeScope(
        user_id=reader.id, conversation_id=forge_scope.conversation_id, repository_ids=forge_scope.repository_ids
    )
    assert await forge.authorization.can(await fake_stores.repository.get(scope.repository_ids[0]), reader)
    with pytest.raises(PermissionDeniedError):
        await forge.push_branch(scope, mocker.Mock(), "owner/repo", BRANCH)
    publication.assert_not_awaited()
    assert not fake_stores.pull_requests.items


async def test_one_conversation_can_open_and_update_multiple_prs(
    forge: AgentForgeService, forge_scope: AgentForgeScope, fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    activity = mocker.patch.object(forge.pulls.activity_service, "record")
    publication = mocker.patch.object(SandboxGit, "push")
    workspace = mocker.Mock()
    for branch in [BRANCH, "docs/examples"]:
        await forge.push_branch(forge_scope, workspace, "owner/repo", branch)
    assert publication.await_args_list == [mocker.call(BRANCH), mocker.call("docs/examples")]

    first = await forge.create_pull_request(forge_scope, "owner/repo", "README", "Details", None, BRANCH)
    second = await forge.create_pull_request(forge_scope, "owner/repo", "Examples", "Details", None, "docs/examples")
    repeated = await forge.create_pull_request(forge_scope, "owner/repo", "Retry", "", "main", BRANCH)
    assert repeated.id == first.id != second.id
    assert repeated.title == "README"
    assert (first.number, second.number) == (1, 2)
    assert len(fake_stores.pull_requests.items) == activity.await_count == 2

    updated = await forge.update_pull_request(forge_scope, "owner/repo", first.number, PullRequestUpdate(body="New"))
    assert updated.body == "New"
    assert updated.head_branch == BRANCH
    assert publication.await_count == 2


async def test_different_bases_have_distinct_pr_identities(
    forge: AgentForgeService, forge_scope: AgentForgeScope
) -> None:
    first = await forge.create_pull_request(forge_scope, "owner/repo", "Change", "Details", "main", BRANCH)
    second = await forge.create_pull_request(forge_scope, "owner/repo", "Change", "Details", "other", BRANCH)
    assert first.id != second.id


@pytest.mark.parametrize("heads", [("base", None), (None, "head"), ("same", "same")])
async def test_pr_needs_published_branches_with_different_tips(
    forge: AgentForgeService, forge_scope: AgentForgeScope, mocker: MockerFixture, heads: tuple[str | None, str | None]
) -> None:
    mocker.patch.object(forge.pulls.repository_service, "branch_heads", return_value=heads)
    with pytest.raises(InvalidInputError):
        await forge.create_pull_request(forge_scope, "owner/repo", "Change", "Details", None, BRANCH)


async def test_issue_creation_is_idempotent_per_tool_call_and_updates_normally(
    forge: AgentForgeService, forge_scope: AgentForgeScope, fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    publication = mocker.patch.object(SandboxGit, "push")
    body = IssueCreate(title="Issue", body="Original")
    first = await forge.create_issue(forge_scope, "owner/repo", body, "first-call")
    repeated = await forge.create_issue(forge_scope, "owner/repo", body, "first-call")
    second = await forge.create_issue(forge_scope, "owner/repo", body, "second-call")
    assert first.id == repeated.id
    assert first.number == repeated.number == 1
    assert second.id != first.id
    assert second.number == 2
    assert len(fake_stores.issues.items) == 2
    updated = await forge.update_issue(forge_scope, "owner/repo", first.number, IssueUpdate(body="Updated"))
    assert updated.body == "Updated"
    assert updated.id == first.id
    publication.assert_not_awaited()
