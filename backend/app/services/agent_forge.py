"""Authorized forge operations for agent capability tools."""

import uuid
from typing import TYPE_CHECKING

from app.clients.agent_repositories import SandboxGit
from app.exceptions import InvalidInputError, PermissionDeniedError
from app.schemas.repositories import (
    IssueCreate,
    IssuePublic,
    IssueUpdate,
    PullRequestCreate,
    PullRequestPublic,
    PullRequestUpdate,
)

if TYPE_CHECKING:
    from pydantic_ai.workspaces import Workspace

    from app.agents.coding import AgentForgeScope
    from app.clients.repositories import RepositoryStore
    from app.clients.users import UserStore
    from app.entities.repositories import Repository
    from app.entities.users import User
    from app.services.authorization import AuthorizationService
    from app.services.issues import IssueService
    from app.services.pull_requests import PullRequestService


class AgentForgeService:
    """Keep identity checks and domain orchestration out of tool implementations."""

    def __init__(
        self,
        repositories: RepositoryStore,
        users: UserStore,
        authorization: AuthorizationService,
        pulls: PullRequestService,
        issues: IssueService,
    ) -> None:
        """Use the normal GitEdge stores, authorization and repository services."""
        self.repositories = repositories
        self.users = users
        self.authorization = authorization
        self.pulls = pulls
        self.issues = issues

    async def authorize(self, scope: AgentForgeScope, repository: str, permission: str) -> tuple[Repository, User]:
        """Restrict every operation to the selected repositories and current account permissions."""
        owner, separator, name = repository.partition("/")
        if not separator or not owner or not name or "/" in name:
            raise InvalidInputError("Use a repository in owner/name format")
        repo = await self.repositories.get_by_owner_and_name(owner, name)
        if repo.id not in scope.repository_ids:
            raise PermissionDeniedError("Repository is not selected in this environment")
        user = await self.users.get(scope.user_id)
        await self.authorization.require(repo, user, permission)
        return repo, user

    async def pull_branch(self, scope: AgentForgeScope, workspace: Workspace, repository: str, branch: str) -> str:
        """Pull only from a selected repository the user can still read."""
        repo, user = await self.authorize(scope, repository, "git:read")
        return await SandboxGit(workspace, repo, user.id).pull(branch)

    async def push_branch(self, scope: AgentForgeScope, workspace: Workspace, repository: str, branch: str) -> None:
        """Push the selected branch under the caller's normal Git permissions."""
        repo, user = await self.authorize(scope, repository, "git:write")
        await SandboxGit(workspace, repo, user.id).push(branch)

    async def create_pull_request(
        self,
        scope: AgentForgeScope,
        repository: str,
        title: str,
        body: str,
        base: str | None,
        head: str,
    ) -> PullRequestPublic:
        """Open a PR between published branches, with a stable identity for retries."""
        repo, user = await self.authorize(scope, repository, "pull_requests:write")
        base_branch = base or repo.default_branch
        before, after = await self.pulls.repository_service.branch_heads(repo.owner.name, repo.name, base_branch, head)
        if not before or not after:
            raise InvalidInputError("Push both branches before opening a PR")
        if before == after:
            raise InvalidInputError("The branches point to the same commit")
        return await self.pulls.create_pull_request(
            repo.owner.name,
            repo.name,
            PullRequestCreate(title=title, body=body, head_branch=head, base_branch=base_branch),
            user,
            pull_id=uuid.uuid5(scope.conversation_id, f"pull:{repo.id}:{head}:{base_branch}"),
        )

    async def update_pull_request(
        self,
        scope: AgentForgeScope,
        repository: str,
        number: int,
        body: PullRequestUpdate,
    ) -> PullRequestPublic:
        """Edit PR metadata independently of the current checkout."""
        repo, user = await self.authorize(scope, repository, "pull_requests:write")
        return await self.pulls.update_pull_request(repo.owner.name, repo.name, number, body, user)

    async def create_issue(
        self, scope: AgentForgeScope, repository: str, body: IssueCreate, call_id: str
    ) -> IssuePublic:
        """Create an issue with a stable identity for retries of the same tool call."""
        repo, user = await self.authorize(scope, repository, "issues:write")
        return await self.issues.create_issue(
            repo.owner.name, repo.name, body, user, issue_id=uuid.uuid5(scope.conversation_id, f"issue:{call_id}")
        )

    async def update_issue(
        self, scope: AgentForgeScope, repository: str, number: int, body: IssueUpdate
    ) -> IssuePublic:
        """Update an issue using the same author/moderation policy as the repository API."""
        repo, user = await self.authorize(scope, repository, "issues:write")
        return await self.issues.update_issue(repo.owner.name, repo.name, number, body, user)
