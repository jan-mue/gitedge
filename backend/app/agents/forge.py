"""PydanticAI capability for GitEdge PR and issue operations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, override

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import UserError
from pydantic_ai.toolsets import FunctionToolset

from app.entities.issues import IssueState
from app.exceptions import ApplicationError
from app.schemas.repositories import IssueCreate, IssueUpdate, PullRequestUpdate

if TYPE_CHECKING:
    from app.agents.coding import AgentForgeScope
    from app.services.agent_forge import AgentForgeService


class ForgeDeps(Protocol):
    """Coding dependencies consumed by the forge capability."""

    forge: AgentForgeService
    forge_scope: AgentForgeScope


tools = FunctionToolset[ForgeDeps](id="gitedge_forge")


@tools.tool
async def pull_branch(ctx: RunContext[ForgeDeps], repository: str, branch: str) -> str:
    """Fast-forward the current checkout from a branch of a selected owner/name repository."""
    try:
        return await ctx.deps.forge.pull_branch(ctx.deps.forge_scope, ctx.workspace, repository, branch)
    except ApplicationError as error:
        raise ModelRetry(str(error.detail)) from error


@tools.tool
async def push_branch(ctx: RunContext[ForgeDeps], repository: str, branch: str) -> str:
    """Run git push -u origin for a named local branch in a selected owner/name repository."""
    try:
        await ctx.deps.forge.push_branch(ctx.deps.forge_scope, ctx.workspace, repository, branch)
    except ApplicationError as error:
        raise ModelRetry(str(error.detail)) from error
    return f"Pushed {branch} to {repository}"


@tools.tool
async def create_pull_request(
    ctx: RunContext[ForgeDeps],
    repository: str,
    title: str,
    body: str,
    head_branch: str,
    base_branch: str | None = None,
) -> dict[str, str | int]:
    """Open or reuse a GitEdge PR between two published branches.

    Args:
        ctx: The authorized agent run context.
        repository: Selected repository in owner/name format.
        title: PR title; commit messages are created with Git, not this tool.
        body: Markdown description, including actual validation results.
        head_branch: The branch already pushed to GitEdge.
        base_branch: Base branch; defaults to the repository's default branch.
    """
    try:
        pull = await ctx.deps.forge.create_pull_request(
            ctx.deps.forge_scope, repository, title, body, base_branch, head_branch
        )
    except ApplicationError as error:
        raise ModelRetry(str(error.detail)) from error
    return {
        "number": pull.number,
        "url": f"/{pull.repo_owner}/{pull.repo_name}/pulls/{pull.number}",
        "title": pull.title,
        "head_branch": pull.head_branch,
    }


@tools.tool
async def update_pull_request(
    ctx: RunContext[ForgeDeps],
    repository: str,
    number: int,
    title: str | None = None,
    body: str | None = None,
    state: Literal["open", "closed"] | None = None,
) -> dict[str, str | int]:
    """Update a GitEdge PR title, body or state. Push commits separately."""
    try:
        pull = await ctx.deps.forge.update_pull_request(
            ctx.deps.forge_scope,
            repository,
            number,
            PullRequestUpdate(title=title, body=body, state=IssueState(state) if state else None),
        )
    except ApplicationError as error:
        raise ModelRetry(str(error.detail)) from error
    return {
        "number": pull.number,
        "url": f"/{pull.repo_owner}/{pull.repo_name}/pulls/{pull.number}",
        "title": pull.title,
        "state": pull.state.value,
    }


@tools.tool
async def create_issue(ctx: RunContext[ForgeDeps], repository: str, title: str, body: str) -> dict[str, str | int]:
    """Create a GitEdge issue in a selected repository."""
    if ctx.tool_call_id is None:
        raise UserError("Issue creation needs a stable tool call ID")
    try:
        issue = await ctx.deps.forge.create_issue(
            ctx.deps.forge_scope, repository, IssueCreate(title=title, body=body), ctx.tool_call_id
        )
    except ApplicationError as error:
        raise ModelRetry(str(error.detail)) from error
    return {
        "number": issue.number,
        "url": f"/{issue.repo_owner}/{issue.repo_name}/issues/{issue.number}",
        "title": issue.title,
    }


@tools.tool
async def update_issue(
    ctx: RunContext[ForgeDeps],
    repository: str,
    number: int,
    title: str | None = None,
    body: str | None = None,
    state: Literal["open", "closed"] | None = None,
) -> dict[str, str | int]:
    """Update the title, Markdown description or open/closed state of a GitEdge issue."""
    try:
        issue = await ctx.deps.forge.update_issue(
            ctx.deps.forge_scope,
            repository,
            number,
            IssueUpdate(title=title, body=body, state=IssueState(state) if state else None),
        )
    except ApplicationError as error:
        raise ModelRetry(str(error.detail)) from error
    return {
        "number": issue.number,
        "url": f"/{issue.repo_owner}/{issue.repo_name}/issues/{issue.number}",
        "title": issue.title,
        "state": issue.state.value,
    }


@dataclass(kw_only=True)
class GitEdgeForge(AbstractCapability[ForgeDeps]):
    """Publish changes and collaborate through authorized GitEdge tools."""

    id: str | None = "gitedge_forge"

    @override
    def get_toolset(self) -> FunctionToolset[ForgeDeps]:
        return tools

    @override
    def get_instructions(self) -> str:
        return (
            "Use git -C with the repository path or cd to it in every shell call. "
            "Use git branch <name> <base> and git switch <name>, or git switch -c. "
            "For independent PRs start each branch from the requested base. "
            "Stage intended changes with git add and commit with git commit. Git identity is configured. "
            "Do not commit .gitedge/agents setup metadata. "
            "Use push_branch for authenticated git push and pull_branch for fast-forward pulls. "
            "For each requested PR, push its branch, then call create_pull_request with that head_branch. "
            "Push follow-up commits to the same branch. PR tools only manage PR metadata. "
            "Include only actual validation results. Use update_pull_request, create_issue and update_issue for "
            "follow-up collaboration. Repositories use owner/name and must belong to this environment. "
            "Return every resulting PR or issue URL to the user."
        )
