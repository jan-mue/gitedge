import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from app.agents.gitedge import GitEdge
from app.services.gitedge import GitEdgeScope, GitEdgeService

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.mark.parametrize("prefix", ["gitedge", "custom", None])
async def test_capability_binds_scope_and_exposes_matching_tool_names(
    mocker: MockerFixture, prefix: str | None
) -> None:
    gitedge = mocker.create_autospec(GitEdgeService, instance=True)
    gitedge.create_issue.return_value = mocker.Mock(number=1, repo_owner="owner", repo_name="repo", title="Issue")
    scope = GitEdgeScope(user_id=uuid.uuid4(), conversation_id=uuid.uuid4(), repository_ids=(uuid.uuid4(),))
    capability = GitEdge[None](service=gitedge, scope=scope)
    assert capability.tool_prefix == "gitedge"
    capability.tool_prefix = prefix
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage(), tool_call_id="issue-call")
    toolset = capability.get_toolset()
    tools = await toolset.get_tools(ctx)
    assert toolset.id == capability.id == "gitedge"
    namespace = f"{prefix}_" if prefix else ""
    assert set(tools) == {
        f"{namespace}create_issue",
        f"{namespace}update_issue",
        f"{namespace}create_pull_request",
        f"{namespace}update_pull_request",
    }
    for name in tools:
        assert name in capability.get_instructions()
    name = f"{namespace}create_issue"
    args = {"repository": "owner/repo", "title": "Issue", "body": "Details"}
    assert await toolset.call_tool(name, args, ctx, tools[name]) == {
        "number": 1,
        "url": "/owner/repo/issues/1",
        "title": "Issue",
    }
    gitedge.create_issue.assert_awaited_once()
    assert gitedge.create_issue.await_args is not None
    supplied_scope, repository, body, call_id = gitedge.create_issue.await_args.args
    assert supplied_scope is scope
    assert repository == "owner/repo"
    assert body.title == "Issue"
    assert call_id == "issue-call"
