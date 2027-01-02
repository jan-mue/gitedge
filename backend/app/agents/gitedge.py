"""PydanticAI capability for GitEdge PR and issue operations."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal, TypedDict, override

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import UserError
from pydantic_ai.toolsets import FunctionToolset

from app.entities.issues import IssueState
from app.exceptions import ApplicationError
from app.schemas.repositories import IssueCreate, IssueUpdate, PullRequestUpdate

if TYPE_CHECKING:
    from app.services.agent_collaboration import AgentCollaborationService, GitEdgeScope


class IssueResult(TypedDict):
    """Fields returned for every GitEdge issue or pull request."""

    number: int
    url: str
    title: str


class PullRequestResult(IssueResult):
    """A newly opened or reused pull request."""

    head_branch: str


class UpdateResult(IssueResult):
    """The current state after editing an issue or pull request."""

    state: Literal["open", "closed", "merged"]


@dataclass(kw_only=True)
class GitEdgeDeps:
    """Services and repository access authorized for the current run."""

    collaboration: AgentCollaborationService = field(repr=False)
    gitedge_scope: GitEdgeScope


gitedge_toolset = FunctionToolset[GitEdgeDeps]()


@gitedge_toolset.tool
async def create_pull_request(
    ctx: RunContext[GitEdgeDeps],
    repository: str,
    title: str,
    body: str,
    head_branch: str,
    base_branch: str | None = None,
) -> PullRequestResult:
    """Open or reuse a GitEdge PR between two published branches.

    Args:
        ctx: The current run's authorized collaboration service and repository scope.
        repository: Selected repository in owner/name format.
        title: PR title; commit messages are created with Git, not this tool.
        body: Markdown description, including actual validation results.
        head_branch: The branch already pushed to GitEdge.
        base_branch: Base branch; defaults to the repository's default branch.
    """
    try:
        pull = await ctx.deps.collaboration.create_pull_request(
            ctx.deps.gitedge_scope, repository, title, body, base_branch, head_branch
        )
    except ApplicationError as error:
        raise ModelRetry(str(error.detail)) from error
    return {
        "number": pull.number,
        "url": f"/{pull.repo_owner}/{pull.repo_name}/pulls/{pull.number}",
        "title": pull.title,
        "head_branch": pull.head_branch,
    }


@gitedge_toolset.tool
async def update_pull_request(
    ctx: RunContext[GitEdgeDeps],
    repository: str,
    number: int,
    title: str | None = None,
    body: str | None = None,
    state: Literal["open", "closed"] | None = None,
) -> UpdateResult:
    """Update a GitEdge PR title, body or state. Push commits separately."""
    try:
        pull = await ctx.deps.collaboration.update_pull_request(
            ctx.deps.gitedge_scope,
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


@gitedge_toolset.tool
async def create_issue(ctx: RunContext[GitEdgeDeps], repository: str, title: str, body: str) -> IssueResult:
    """Create a GitEdge issue in a selected repository."""
    if ctx.tool_call_id is None:
        raise UserError("Issue creation needs a stable tool call ID")
    try:
        issue = await ctx.deps.collaboration.create_issue(
            ctx.deps.gitedge_scope, repository, IssueCreate(title=title, body=body), ctx.tool_call_id
        )
    except ApplicationError as error:
        raise ModelRetry(str(error.detail)) from error
    return {
        "number": issue.number,
        "url": f"/{issue.repo_owner}/{issue.repo_name}/issues/{issue.number}",
        "title": issue.title,
    }


@gitedge_toolset.tool
async def update_issue(
    ctx: RunContext[GitEdgeDeps],
    repository: str,
    number: int,
    title: str | None = None,
    body: str | None = None,
    state: Literal["open", "closed"] | None = None,
) -> UpdateResult:
    """Update the title, Markdown description or open/closed state of a GitEdge issue."""
    try:
        issue = await ctx.deps.collaboration.update_issue(
            ctx.deps.gitedge_scope,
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
class GitEdge(AbstractCapability[GitEdgeDeps]):
    """Manage issues and pull requests in the user's selected GitEdge repositories."""

    id: str | None = "gitedge"
    description: str | None = "Manage GitEdge issues and pull requests."
    tool_prefix: str | None = "gitedge"

    @property
    def _prefix(self) -> str:
        return f"{self.tool_prefix}_" if self.tool_prefix else ""

    @override
    def get_instructions(self) -> str:
        prefix = self._prefix
        return (
            "Use git -C with the repository path or cd to it in every shell call. "
            "Use git branch <name> <base> and git switch <name>, or git switch -c. "
            "For independent PRs start each branch from the requested base. "
            "Stage intended changes with git add and commit with git commit. Git identity is configured. "
            "Do not commit .gitedge/agents setup metadata. "
            "Run git pull --ff-only and git push -u origin <branch> directly in the shell. "
            "Git credentials are temporary. Never print or store them. For each requested PR, push its branch, "
            f"then call {prefix}create_pull_request with that head_branch. "
            "Push follow-up commits to the same branch. PR tools only manage PR metadata. "
            "Include only actual validation results. "
            f"Use {prefix}update_pull_request, {prefix}create_issue and {prefix}update_issue for "
            "follow-up collaboration. Repositories use owner/name and must belong to this environment. "
            "Return every resulting PR or issue URL to the user."
        )

    @override
    def get_toolset(self) -> FunctionToolset[GitEdgeDeps]:
        """Apply this capability's prefix without mutating the shared tool definitions."""
        return FunctionToolset[GitEdgeDeps](
            [replace(tool, name=f"{self._prefix}{tool.name}") for tool in gitedge_toolset.tools.values()],
            id=self.id,
        )
