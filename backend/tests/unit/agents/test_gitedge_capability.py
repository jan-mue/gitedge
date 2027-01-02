import uuid
from typing import TYPE_CHECKING

from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from app.agents.gitedge_capability import GitEdge, GitEdgeDeps, gitedge_toolset
from app.services.agent_collaboration import AgentCollaborationService, GitEdgeScope

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


async def test_capability_uses_run_scope_and_exposes_matching_tool_names(mocker: MockerFixture) -> None:
    collaboration = mocker.create_autospec(AgentCollaborationService, instance=True)
    collaboration.create_issue.return_value = mocker.Mock(number=1, repo_owner="owner", repo_name="repo", title="Issue")
    scope = GitEdgeScope(user_id=uuid.uuid4(), conversation_id=uuid.uuid4(), repository_ids=(uuid.uuid4(),))
    deps = GitEdgeDeps(collaboration=collaboration, gitedge_scope=scope)
    capability = GitEdge()
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage(), tool_call_id="issue-call")
    toolset = capability.get_toolset()
    tools = await toolset.get_tools(ctx)
    assert toolset is gitedge_toolset
    assert toolset.id == capability.id == "gitedge"
    assert set(tools) == {"create_issue", "update_issue", "create_pull_request", "update_pull_request"}
    for name, tool in tools.items():
        assert tool.tool_def.sequential
        assert name in capability.get_instructions()
    name = "create_issue"
    args = {"repository": "owner/repo", "title": "Issue", "body": "Details"}
    assert await toolset.call_tool(name, args, ctx, tools[name]) == {
        "number": 1,
        "url": "/owner/repo/issues/1",
        "title": "Issue",
    }
    collaboration.create_issue.assert_awaited_once()
    assert collaboration.create_issue.await_args is not None
    supplied_scope, repository, body, call_id = collaboration.create_issue.await_args.args
    assert supplied_scope is scope
    assert repository == "owner/repo"
    assert body.title == "Issue"
    assert call_id == "issue-call"


async def test_tool_return_schemas_require_the_fields_each_operation_returns(mocker: MockerFixture) -> None:
    scope = GitEdgeScope(user_id=uuid.uuid4(), conversation_id=uuid.uuid4(), repository_ids=())
    deps = GitEdgeDeps(collaboration=mocker.Mock(), gitedge_scope=scope)
    capability = GitEdge()
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    tools = await capability.get_toolset().get_tools(ctx)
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


async def test_shared_toolset_uses_each_runs_service_and_scope(mocker: MockerFixture) -> None:
    toolset = GitEdge().get_toolset()
    name = "create_pull_request"
    args = {"repository": "owner/repo", "title": "Change", "body": "Details", "head_branch": "feature"}
    for number in (1, 2):
        service = mocker.create_autospec(AgentCollaborationService, instance=True)
        service.create_pull_request.return_value = mocker.Mock(
            number=number, repo_owner="owner", repo_name="repo", title="Change", head_branch="feature"
        )
        scope = GitEdgeScope(user_id=uuid.uuid4(), conversation_id=uuid.uuid4(), repository_ids=(uuid.uuid4(),))
        deps = GitEdgeDeps(collaboration=service, gitedge_scope=scope)
        ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
        tools = await toolset.get_tools(ctx)
        result = await toolset.call_tool(name, args, ctx, tools[name])
        assert result["number"] == number
        service.create_pull_request.assert_awaited_once_with(scope, "owner/repo", "Change", "Details", None, "feature")
