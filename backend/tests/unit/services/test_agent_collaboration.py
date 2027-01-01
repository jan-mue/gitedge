"""Selected-repository authorization and durable GitEdge publication behavior."""

import uuid
from typing import TYPE_CHECKING

import pytest

from app.clients.git.merges import GitMergeClient
from app.entities.repositories import Repository
from app.entities.users import User
from app.exceptions import InvalidInputError, PermissionDeniedError
from app.schemas.repositories import IssueCreate, IssueUpdate, PullRequestUpdate
from app.services.activity import ActivityService
from app.services.agent_collaboration import AgentCollaborationService, GitEdgeScope
from app.services.authorization import AuthorizationService
from app.services.issues import IssueService
from app.services.pull_requests import PullRequestService
from app.services.repositories import RepositoryService

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


BRANCH = "docs/update-readme"


@pytest.fixture
def gitedge_scope(fake_stores: FakeStores) -> GitEdgeScope:
    user = User(name="owner", lower_name="owner", email="owner@example.com", hashed_password="unused")
    fake_stores.users.persist(user)
    repo = Repository(name="repo", owner_id=user.id)
    fake_stores.repository.persist(repo)
    return GitEdgeScope(user_id=user.id, conversation_id=uuid.uuid4(), repository_ids=(repo.id,))


@pytest.fixture
def collaboration(fake_stores: FakeStores, mocker: MockerFixture) -> AgentCollaborationService:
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
    return AgentCollaborationService(fake_stores.repository, fake_stores.users, authorization, pulls, issues)


@pytest.mark.parametrize("repository", ["repo", "/repo", "owner/", "owner/repo/extra"])
async def test_repository_names_must_have_exactly_one_owner_and_name(
    collaboration: AgentCollaborationService, gitedge_scope: GitEdgeScope, repository: str
) -> None:
    with pytest.raises(InvalidInputError, match="owner/name"):
        await collaboration.authorize(gitedge_scope, repository, "issues:write")


async def test_owned_but_unselected_repository_is_rejected(
    collaboration: AgentCollaborationService, gitedge_scope: GitEdgeScope, fake_stores: FakeStores
) -> None:
    fake_stores.repository.persist(Repository(name="other", owner_id=gitedge_scope.user_id))
    with pytest.raises(PermissionDeniedError, match="not selected"):
        await collaboration.create_pull_request(gitedge_scope, "owner/other", "Change", "Body", None, BRANCH)
    assert not fake_stores.pull_requests.items


async def test_inactive_account_cannot_create_an_issue(
    collaboration: AgentCollaborationService, gitedge_scope: GitEdgeScope, fake_stores: FakeStores
) -> None:
    user = await fake_stores.users.get(gitedge_scope.user_id)
    user.is_active = False
    with pytest.raises(PermissionDeniedError):
        await collaboration.create_issue(gitedge_scope, "owner/repo", IssueCreate(title="Issue"), "call")
    assert not fake_stores.issues.items


async def test_one_conversation_can_open_and_update_multiple_prs(
    collaboration: AgentCollaborationService,
    gitedge_scope: GitEdgeScope,
    fake_stores: FakeStores,
    mocker: MockerFixture,
) -> None:
    activity = mocker.patch.object(collaboration.pulls.activity_service, "record")
    first = await collaboration.create_pull_request(gitedge_scope, "owner/repo", "README", "Details", None, BRANCH)
    second = await collaboration.create_pull_request(
        gitedge_scope, "owner/repo", "Examples", "Details", None, "docs/examples"
    )
    repeated = await collaboration.create_pull_request(gitedge_scope, "owner/repo", "Retry", "", "main", BRANCH)
    assert repeated.id == first.id != second.id
    assert repeated.title == "README"
    assert (first.number, second.number) == (1, 2)
    assert len(fake_stores.pull_requests.items) == activity.await_count == 2

    updated = await collaboration.update_pull_request(
        gitedge_scope, "owner/repo", first.number, PullRequestUpdate(body="New")
    )
    assert updated.body == "New"
    assert updated.head_branch == BRANCH


async def test_different_bases_have_distinct_pr_identities(
    collaboration: AgentCollaborationService, gitedge_scope: GitEdgeScope
) -> None:
    first = await collaboration.create_pull_request(gitedge_scope, "owner/repo", "Change", "Details", "main", BRANCH)
    second = await collaboration.create_pull_request(gitedge_scope, "owner/repo", "Change", "Details", "other", BRANCH)
    assert first.id != second.id


@pytest.mark.parametrize("heads", [("base", None), (None, "head"), ("same", "same")])
async def test_pr_needs_published_branches_with_different_tips(
    collaboration: AgentCollaborationService,
    gitedge_scope: GitEdgeScope,
    mocker: MockerFixture,
    heads: tuple[str | None, str | None],
) -> None:
    mocker.patch.object(collaboration.pulls.repository_service, "branch_heads", return_value=heads)
    with pytest.raises(InvalidInputError):
        await collaboration.create_pull_request(gitedge_scope, "owner/repo", "Change", "Details", None, BRANCH)


async def test_issue_creation_is_idempotent_per_tool_call_and_updates_normally(
    collaboration: AgentCollaborationService, gitedge_scope: GitEdgeScope, fake_stores: FakeStores
) -> None:
    body = IssueCreate(title="Issue", body="Original")
    first = await collaboration.create_issue(gitedge_scope, "owner/repo", body, "first-call")
    repeated = await collaboration.create_issue(gitedge_scope, "owner/repo", body, "first-call")
    second = await collaboration.create_issue(gitedge_scope, "owner/repo", body, "second-call")
    assert first.id == repeated.id
    assert first.number == repeated.number == 1
    assert second.id != first.id
    assert second.number == 2
    assert len(fake_stores.issues.items) == 2
    updated = await collaboration.update_issue(gitedge_scope, "owner/repo", first.number, IssueUpdate(body="Updated"))
    assert updated.body == "Updated"
    assert updated.id == first.id
