import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from app.agents.coding import CodingAgentDeps
from app.agents.gitedge_capability import (
    GitEdge,
    GitEdgeDeps,
    create_issue,
    create_pull_request,
    gitedge_toolset,
    update_issue,
    update_pull_request,
)
from app.clients.git.merges import GitMergeClient
from app.entities.repositories import Repository
from app.entities.users import User
from app.schemas.authorization import RepositoryCollaborator
from app.services.activity import ActivityService
from app.services.authorization import AuthorizationService
from app.services.issues import IssueService
from app.services.pull_requests import PullRequestService
from app.services.repositories import RepositoryService

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


BRANCH = "docs/update-readme"


@pytest.fixture
def ctx(fake_stores: FakeStores, mocker: MockerFixture) -> RunContext[GitEdgeDeps]:
    user = User(name="owner", lower_name="owner", email="owner@example.com", hashed_password="unused")
    fake_stores.users.persist(user)
    repo = Repository(name="repo", owner_id=user.id, default_branch="trunk", is_private=True)
    fake_stores.repository.persist(repo)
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
    deps = CodingAgentDeps(
        user=user, conversation_id=uuid.uuid4(), pulls=pulls, issues=issues, sandbox=mocker.Mock(), repositories=[]
    )
    return RunContext(deps=deps, model=TestModel(), usage=RunUsage(), tool_call_id="issue-call")


async def test_tool_names_and_schemas(ctx: RunContext[GitEdgeDeps]) -> None:
    capability = GitEdge()
    toolset = capability.get_toolset()
    tools = await toolset.get_tools(ctx)
    assert toolset is gitedge_toolset
    assert toolset.id == capability.id == "gitedge"
    assert set(tools) == {"create_issue", "update_issue", "create_pull_request", "update_pull_request"}
    for name, tool in tools.items():
        assert tool.tool_def.sequential
        assert name in capability.get_instructions()
    common = {"number": "integer", "url": "string", "title": "string"}
    for name, fields in {
        "create_issue": common,
        "create_pull_request": {**common, "head_branch": "string"},
        "update_issue": {**common, "state": "string"},
        "update_pull_request": {**common, "state": "string"},
    }.items():
        schema = tools[name].tool_def.return_schema
        assert schema is not None
        assert set(schema["required"]) == set(fields)
        assert {key: value["type"] for key, value in schema["properties"].items()} == fields


@pytest.mark.parametrize("repository", ["repo", "/repo", "owner/", "owner/repo/extra"])
async def test_repository_requires_owner_and_name(ctx: RunContext[GitEdgeDeps], repository: str) -> None:
    with pytest.raises(ModelRetry, match="owner/name"):
        await create_issue(ctx, repository, "Issue", "Details")


async def test_unattached_private_repository_requires_permission(
    ctx: RunContext[GitEdgeDeps], fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    other = User(name="other", lower_name="other", email="other@example.com", hashed_password="unused")
    fake_stores.users.persist(other)
    repo = Repository(name="private", owner_id=other.id, is_private=True, default_branch="main")
    fake_stores.repository.persist(repo)
    heads = mocker.patch.object(ctx.deps.pulls.repository_service, "branch_heads")
    with pytest.raises(ModelRetry, match="permission"):
        await create_pull_request(ctx, "other/private", "Change", "Body", BRANCH)
    with pytest.raises(ModelRetry, match="permission"):
        await create_issue(ctx, "other/private", "Issue", "Body")
    with pytest.raises(ModelRetry, match="permission"):
        await update_issue(ctx, "other/private", 1, title="New")
    with pytest.raises(ModelRetry, match="permission"):
        await update_pull_request(ctx, "other/private", 1, title="New")
    heads.assert_not_awaited()
    assert not fake_stores.issues.items
    assert not fake_stores.pull_requests.items

    grant = RepositoryCollaborator(repository_id=repo.id, user_id=ctx.deps.user.id, role="read")
    await fake_stores.authorization.save(grant)
    heads.return_value = ("base", "head")
    pull = await create_pull_request(ctx, "other/private", "Change", "Body", BRANCH)
    assert pull["url"] == "/other/private/pulls/1"

    await fake_stores.authorization.remove(grant)
    with pytest.raises(ModelRetry, match="permission"):
        await create_pull_request(ctx, "other/private", "Retry", "Body", BRANCH)
    heads.assert_awaited_once()


async def test_inactive_account_cannot_create_an_issue(ctx: RunContext[GitEdgeDeps]) -> None:
    ctx.deps.user.is_active = False
    with pytest.raises(ModelRetry, match="permission"):
        await create_issue(ctx, "owner/repo", "Issue", "Body")


async def test_publish_multiple_prs_outside_environment_and_retry(
    ctx: RunContext[GitEdgeDeps], fake_stores: FakeStores, mocker: MockerFixture
) -> None:
    activity = mocker.patch.object(ctx.deps.pulls.activity_service, "record")
    first = await create_pull_request(ctx, "owner/repo", "README", "Details", BRANCH)
    second = await create_pull_request(ctx, "owner/repo", "Examples", "Details", "docs/examples")
    repeated = await create_pull_request(ctx, "owner/repo", "Retry", "", BRANCH, "trunk")
    assert first == repeated
    assert first["title"] == "README"
    assert (first["number"], second["number"]) == (1, 2)
    assert len(fake_stores.pull_requests.items) == activity.await_count == 2
    updated = await update_pull_request(ctx, "owner/repo", first["number"], title="New")
    assert updated["title"] == "New"
    assert updated["url"] == first["url"]


async def test_different_bases_have_distinct_pr_identities(ctx: RunContext[GitEdgeDeps]) -> None:
    first = await create_pull_request(ctx, "owner/repo", "Change", "Details", BRANCH, "main")
    second = await create_pull_request(ctx, "owner/repo", "Change", "Details", BRANCH, "other")
    assert first["number"] != second["number"]


@pytest.mark.parametrize("heads", [("base", None), (None, "head"), ("same", "same")])
async def test_pr_needs_published_branches_with_different_tips(
    ctx: RunContext[GitEdgeDeps], mocker: MockerFixture, heads: tuple[str | None, str | None]
) -> None:
    mocker.patch.object(ctx.deps.pulls.repository_service, "branch_heads", return_value=heads)
    with pytest.raises(ModelRetry, match="branches"):
        await create_pull_request(ctx, "owner/repo", "Change", "Details", BRANCH)


async def test_issue_retries_are_idempotent_per_call(ctx: RunContext[GitEdgeDeps], fake_stores: FakeStores) -> None:
    tools = await gitedge_toolset.get_tools(ctx)
    args = {"repository": "owner/repo", "title": "Issue", "body": "Original"}
    first = await gitedge_toolset.call_tool("create_issue", args, ctx, tools["create_issue"])
    assert await create_issue(ctx, "owner/repo", "Issue", "Original") == first
    ctx.tool_call_id = "second-call"
    second = await create_issue(ctx, "owner/repo", "Issue", "Original")
    assert first["number"] != second["number"]
    assert len(fake_stores.issues.items) == 2
    updated = await update_issue(ctx, "owner/repo", first["number"], title="Updated")
    assert updated["title"] == "Updated"
    assert updated["url"] == first["url"]
