"""In-memory fakes for clients used in unit tests."""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import TYPE_CHECKING, override

from pydantic_ai.conversation_store import InMemoryConversationStore
from sqlalchemy.schema import ColumnDefault

from app.clients.activity import ActivityStore
from app.clients.agent_credentials import AgentCredentialStore
from app.clients.agent_streams import AgentEventStore
from app.clients.agent_traces import AgentTraceStore
from app.clients.agents import AgentConversationStore, AgentEnvironmentStore, AgentRunStore
from app.clients.authorization import AccessEntity, AuthorizationStore
from app.clients.blob_storage import BlobStorageClient
from app.clients.cache import AbstractCacheClient
from app.clients.comments import CommentStore
from app.clients.database import CrudStore
from app.clients.email import EmailClient
from app.clients.issues import IssueStore
from app.clients.notifications import (
    NotificationDeliveryPreference,
    NotificationPage,
    NotificationStore,
    notification_thread,
)
from app.clients.organizations import OrganizationStore
from app.clients.personal_access_tokens import AUTHENTICATION_LIMIT, AUTHENTICATION_WINDOW, PersonalAccessTokenStore
from app.clients.pull_requests import PullRequestStore
from app.clients.redis import AbstractRedisClient
from app.clients.releases import ReleaseStore
from app.clients.repositories import RepositoryStore
from app.clients.reviews import ReviewStore
from app.clients.stars import StarStore
from app.clients.users import UserStore
from app.clients.watchers import WatcherStore
from app.config import settings
from app.entities.activity import AGENT_ACTIVITY_KINDS, Activity, ActivityKind, ActivityTargetType
from app.entities.agents import AgentCredential
from app.entities.authorization import Team
from app.entities.base import Base
from app.entities.comments import Comment
from app.entities.issues import Issue, IssueState
from app.entities.notifications import Notification
from app.entities.organizations import Organization
from app.entities.personal_access_tokens import PersonalAccessToken
from app.entities.principals import Principal, PrincipalType
from app.entities.pull_requests import PullRequest
from app.entities.reactions import CommentReaction
from app.entities.releases import Release
from app.entities.repositories import Repository
from app.entities.reviews import PullRequestReview, PullRequestReviewWorkspace
from app.entities.stars import Star
from app.entities.users import User
from app.entities.watchers import Watcher
from app.exceptions import (
    IssueNotFoundError,
    NotFoundError,
    OwnerNotFoundError,
    PullRequestNotFoundError,
    RepositoryNotFoundError,
)
from app.permissions import (
    Actor,
    RepositoryVisibility,
    Resource,
    ScopeGrant,
    owner_domain,
    policy_enforcer,
    repository_domain,
    scoped_enforcer,
)
from app.schemas.activity import ActivityTargetPreview
from app.schemas.authorization import OrganizationMember, RepositoryCollaborator, TeamMember
from app.schemas.notifications import REPOSITORY_NOTIFICATION_CATEGORIES, NotificationFilter
from app.utils.security import get_password_hash

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

    import casbin

    from app.clients.agent_traces import RepositoryTrace
    from app.entities.agents import AgentConversation, AgentEnvironment, AgentRun

logger = logging.getLogger(__name__)


class FakeEmailClient(EmailClient):
    @override
    def send_email(self, email_to: str, subject: str = "", html_content: str = "") -> None:
        logger.info("Sending email to %s with subject %s and content %s", email_to, subject, html_content)


class FakeBlobStorageClient(BlobStorageClient):
    """In-memory blob storage client."""

    def __init__(self) -> None:
        """Initialize the client."""
        self.objects: dict[str, bytes] = {}

    @override
    async def put(self, key: str, data: bytes) -> None:
        """Store binary data at the given key."""
        self.objects[key] = data

    @override
    async def get(self, key: str) -> bytes | None:
        """Retrieve binary data for the given key."""
        return self.objects.get(key)

    @override
    async def delete(self, key: str) -> None:
        """Delete data at the given key."""
        self.objects.pop(key, None)

    @override
    async def list_keys(self, prefix: str) -> list[str]:
        """List all keys with the given prefix."""
        return [key for key in self.objects if key.startswith(prefix)]


class FakeRedisClient(AbstractRedisClient):
    """In-memory Redis client."""

    def __init__(self) -> None:
        """Initialize the client."""
        self.values: dict[str, bytes] = {}

    @override
    async def compare_and_set(self, expected: dict[str, str | None], updates: dict[str, str | None]) -> bool:
        """Check and update the fake without yielding between reads and writes."""
        if any(
            self.values.get(key) != (value.encode() if value is not None else None) for key, value in expected.items()
        ):
            return False
        for key, value in updates.items():
            if value is None:
                self.values.pop(key, None)
            else:
                self.values[key] = value.encode()
        return True

    @override
    async def get(self, key: str) -> bytes | None:
        """Get a value from Redis."""
        return self.values.get(key)

    @override
    async def set(self, key: str, value: str | bytes) -> None:
        """Set a value in Redis."""
        self.values[key] = value.encode() if isinstance(value, str) else value

    @override
    async def delete(self, key: str) -> None:
        """Delete a key from Redis."""
        self.values.pop(key, None)

    @override
    async def scan_keys(self, pattern: str) -> list[str]:
        """Scan for keys matching a pattern."""
        return fnmatch.filter(self.values, pattern)


class FakeCacheClient(AbstractCacheClient):
    """In-memory cache client keyed by group."""

    def __init__(self) -> None:
        """Initialize the client."""
        self.values: dict[tuple[str, str], str] = {}

    @override
    async def get(self, key: str, *, group: str) -> str | None:
        """Get a value from the cache."""
        return self.values.get((group, key))

    @override
    async def set(self, key: str, value: str, *, ttl: int, group: str) -> None:
        """Set a value in the cache."""
        self.values[(group, key)] = value

    @override
    async def invalidate(self, group: str) -> None:
        """Drop every entry in a group."""
        for entry in [entry for entry in self.values if entry[0] == group]:
            del self.values[entry]


class FakeCrudStore[T: Base](CrudStore[T]):
    """In-memory CRUD store."""

    entity_name: str = "Resource"

    def __init__(self) -> None:
        """Initialize the store."""
        self.items: dict[uuid.UUID, T] = {}

    def persist(self, obj: T) -> None:
        """Insert an entity synchronously, assigning an id and timestamp."""
        for column in type(obj).__mapper__.columns:
            default = column.default
            if isinstance(default, ColumnDefault) and default.is_scalar and getattr(obj, column.key, None) is None:
                setattr(obj, column.key, default.arg)
        if obj.id is None:
            obj.id = uuid.uuid4()
        if obj.created_at is None:
            obj.created_at = datetime.now(UTC)
        if obj.updated_at is None:
            obj.updated_at = datetime.now(UTC)
        self.items[obj.id] = obj

    @override
    async def find(self, primary_key: uuid.UUID) -> T | None:
        """Find an entity by its primary key."""
        return self.items.get(primary_key)

    @override
    async def get(self, primary_key: uuid.UUID) -> T:
        """Get an entity by its primary key, raising when absent."""
        entity = self.items.get(primary_key)
        if entity is None:
            raise NotFoundError(f"{self.entity_name} not found")
        return entity

    @override
    async def get_all(self, offset: int = 0, limit: int = 100) -> list[T]:
        """Get all entities with pagination."""
        return list(self.items.values())[offset : offset + limit]

    @override
    async def count(self) -> int:
        """Count all entities."""
        return len(self.items)

    @override
    async def add(self, obj: T) -> None:
        """Add a new entity."""
        self.persist(obj)

    @override
    async def update(self, obj: T, new_data: dict[str, Any] | None = None) -> None:
        """Update an existing entity."""
        if new_data:
            for key, value in new_data.items():
                setattr(obj, key, value)
        obj.updated_at = datetime.now(UTC)
        self.items[obj.id] = obj

    @override
    async def delete(self, obj: T) -> None:
        """Delete an entity."""
        self.items.pop(obj.id, None)

    @override
    async def refresh(self, obj: T) -> None:
        """Refresh an entity (no-op for in-memory storage)."""


class FakeUserStore(FakeCrudStore[User], UserStore):
    """In-memory user store."""

    entity_name = "User"

    @override
    async def get_by_email(self, email: str) -> User | None:
        """Get a user by their email address."""
        return next((user for user in self.items.values() if user.email == email), None)

    @override
    async def find_by_name(self, name: str) -> User | None:
        """Find a user by their name (case-insensitive)."""
        return next((user for user in self.items.values() if user.lower_name == name.lower()), None)

    @override
    async def search(self, query: str, limit: int = 20) -> list[User]:
        query = query.strip().casefold()
        return sorted(
            (
                user
                for user in self.items.values()
                if user.is_active
                and any(query in value.casefold() for value in (user.name, user.display_name or "", user.email))
            ),
            key=lambda user: user.lower_name,
        )[:limit]


class FakeOrganizationStore(FakeCrudStore[Organization], OrganizationStore):
    """In-memory organization store."""

    entity_name = "Organization"

    @override
    async def find_by_name(self, name: str) -> Organization | None:
        """Find an organization by its name (case-insensitive)."""
        return next(
            (organization for organization in self.items.values() if organization.lower_name == name.lower()), None
        )


class FakeRepositoryStore(FakeCrudStore[Repository], RepositoryStore):
    """In-memory repository store."""

    entity_name = "Repository"

    def __init__(self, users: FakeUserStore | None = None, organizations: FakeOrganizationStore | None = None) -> None:
        """Initialize the store.

        Args:
            users: Optional user store used to resolve owners.
            organizations: Optional organization store used to resolve owners.
        """
        super().__init__()
        self.users = users
        self.organizations = organizations
        self.release_store: FakeReleaseStore | None = None
        self.stores: FakeStores | None = None

    def _owner(self, repository: Repository) -> Principal | None:
        """Resolve a repository's owner principal."""
        if self.organizations is not None:
            organization = self.organizations.items.get(repository.owner_id)
            if organization is not None:
                return organization
        if self.users is not None:
            return self.users.items.get(repository.owner_id)
        return None

    def _hydrate(self, repository: Repository, *, include_releases: bool = False) -> Repository:
        """Populate a repository's relationships from the other fake stores."""
        owner = self._owner(repository)
        if owner is not None:
            repository.owner = owner
        if repository.fork_of_id is not None:
            fork_of = self.items.get(repository.fork_of_id)
            if fork_of is not None:
                repository.fork_of = fork_of
        if include_releases and self.release_store is not None:
            repository.releases = self.release_store.releases_for(repository.id)
        return repository

    @override
    async def delete(self, obj: Repository) -> None:
        """Delete dependent records and detach independent forks."""
        for fork in self.items.values():
            if fork.fork_of_id == obj.id:
                fork.fork_of_id = None
                fork.fork_of = None
        if self.stores is not None:
            stores = self.stores
            issue_ids = {issue.id for issue in stores.issues.items.values() if issue.repo_id == obj.id}
            issue_ids.update(
                pr.id
                for pr in stores.pull_requests.items.values()
                if obj.id in (pr.repo_id, pr.head_repo_id, pr.base_repo_id)
            )
            for comment in list(stores.comments.items.values()):
                if comment.issue_id in issue_ids:
                    await stores.comments.delete(comment)
            for issue in list(stores.issues.items.values()):
                if issue.id in issue_ids:
                    await stores.issues.delete(issue)
            for pr in list(stores.pull_requests.items.values()):
                if pr.id in issue_ids:
                    await stores.pull_requests.delete(pr)
            for store in (stores.stars, stores.watchers, stores.releases, stores.activity):
                for record in list(store.items.values()):
                    if record.repo_id == obj.id:
                        store.items.pop(record.id, None)
        await super().delete(obj)

    @override
    async def find(self, primary_key: uuid.UUID) -> Repository | None:
        """Find a repository by its primary key."""
        repository = self.items.get(primary_key)
        return self._hydrate(repository) if repository is not None else None

    @override
    async def get_all(self, offset: int = 0, limit: int = 100) -> list[Repository]:
        """Get all repositories with pagination."""
        return [self._hydrate(repository) for repository in list(self.items.values())[offset : offset + limit]]

    @override
    async def add(self, obj: Repository) -> None:
        """Add a repository and populate its relationships."""
        self.persist(obj)
        self._hydrate(obj)

    @override
    async def find_by_owner_and_name(
        self, owner: str, name: str, *, include_releases: bool = False
    ) -> Repository | None:
        """Find a repository by its owner name and name, or None."""
        for repository in self.items.values():
            principal = self._owner(repository)
            if repository.name == name and principal is not None and principal.name.lower() == owner.lower():
                return self._hydrate(repository, include_releases=include_releases)
        return None

    @override
    async def get_by_owner_and_name(self, owner: str, name: str, *, include_releases: bool = False) -> Repository:
        """Get a repository by its owner name and name, raising when absent."""
        repository = await self.find_by_owner_and_name(owner, name, include_releases=include_releases)
        if repository is None:
            raise RepositoryNotFoundError
        return repository

    @override
    async def resolve_owner(self, owner: str) -> tuple[uuid.UUID, PrincipalType]:
        """Resolve an owner name to its principal id and type, raising when absent."""
        if self.users is not None:
            for user in self.users.items.values():
                if user.lower_name == owner.lower():
                    return user.id, PrincipalType.USER
        if self.organizations is not None:
            for organization in self.organizations.items.values():
                if organization.lower_name == owner.lower():
                    return organization.id, PrincipalType.ORGANIZATION
        raise OwnerNotFoundError

    @override
    async def get_by_ids(self, repository_ids: list[uuid.UUID]) -> list[Repository]:
        return [self._hydrate(repository) for repository in self.items.values() if repository.id in repository_ids]

    @override
    async def get_by_owner(self, owner_id: uuid.UUID, offset: int = 0, limit: int = 100) -> list[Repository]:
        """Get all repositories owned by a principal."""
        repositories = [repository for repository in self.items.values() if repository.owner_id == owner_id]
        return [self._hydrate(repository) for repository in repositories[offset : offset + limit]]

    @override
    async def list_by_fork_of(
        self,
        fork_of_id: uuid.UUID,
        offset: int = 0,
        limit: int = 100,
        *,
        allowed_repository_ids: Sequence[uuid.UUID] | None = None,
        visibility: RepositoryVisibility | None = None,
    ) -> list[Repository]:
        repositories = await self._accessible_forks(fork_of_id, allowed_repository_ids, visibility)
        repositories.sort(key=lambda repository: (repository.created_at, repository.id), reverse=True)
        return [self._hydrate(repository) for repository in repositories[offset : offset + limit]]

    @override
    async def count_by_fork_of(
        self,
        fork_of_id: uuid.UUID,
        *,
        allowed_repository_ids: Sequence[uuid.UUID] | None = None,
        visibility: RepositoryVisibility | None = None,
    ) -> int:
        """Count with the same visibility and credential scope as the page."""
        return len(await self._accessible_forks(fork_of_id, allowed_repository_ids, visibility))

    async def _accessible_forks(
        self,
        fork_of_id: uuid.UUID,
        allowed_repository_ids: Sequence[uuid.UUID] | None,
        visibility: RepositoryVisibility | None,
    ) -> list[Repository]:
        result = []
        for repository in self.items.values():
            if repository.fork_of_id != fork_of_id:
                continue
            if allowed_repository_ids is not None and repository.id not in allowed_repository_ids:
                continue
            if visibility is not None:
                visible = visibility.unrestricted or (visibility.public_read and not repository.is_private)
                visible = visible or (visibility.owned_read and repository.owner_id == visibility.user_id)
                if not visible and visibility.user_id is not None and self.stores is not None:
                    enforcer = await self.stores.authorization.enforcer(
                        visibility.user_id,
                        [
                            repository_domain(repository.owner_id, repository.id),
                            owner_domain(repository.owner_id),
                            f"{owner_domain(repository.owner_id)}/*",
                        ],
                    )
                    visible = any(
                        enforcer.get_named_role_manager("g2").has_link(
                            f"user:{visibility.user_id}", role, repository_domain(repository.owner_id, repository.id)
                        )
                        for role in visibility.roles
                    )
                if not visible:
                    continue
            result.append(repository)
        return result

    @override
    async def count_forks_by_repos(self, repo_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Count forks for multiple repositories, keyed by repository id."""
        return {
            repo_id: sum(1 for repository in self.items.values() if repository.fork_of_id == repo_id)
            for repo_id in repo_ids
        }


class FakeIssueStore(FakeCrudStore[Issue], IssueStore):
    """In-memory issue store."""

    entity_name = "Issue"

    def __init__(self, users: FakeUserStore | None = None, comment_store: FakeCommentStore | None = None) -> None:
        """Initialize the store."""
        super().__init__()
        self.users = users
        self.comment_store = comment_store

    def _hydrate(self, issue: Issue) -> Issue:
        """Populate the issue's author and comments from the other fake stores."""
        if self.users is not None:
            author = self.users.items.get(issue.author_id)
            if author is not None:
                issue.author = author
        if self.comment_store is not None:
            issue.comments = self.comment_store.comments_for(issue.id)
        return issue

    @override
    async def add(self, obj: Issue) -> None:
        """Add an issue and populate its relationships."""
        self.persist(obj)
        self._hydrate(obj)

    @override
    async def get_by_number(self, repo_id: uuid.UUID, number: int) -> Issue:
        """Get an issue by repository id and number, raising when absent."""
        issue = next(
            (issue for issue in self.items.values() if issue.repo_id == repo_id and issue.number == number),
            None,
        )
        if issue is None:
            raise IssueNotFoundError
        return self._hydrate(issue)

    @override
    async def list_by_repo(self, repo_id: uuid.UUID, state: IssueState | None = None) -> list[Issue]:
        """List issues for a repository, newest first."""
        issues = [issue for issue in self.items.values() if issue.repo_id == repo_id]
        if state is not None:
            issues = [issue for issue in issues if issue.state == state]
        return [self._hydrate(issue) for issue in sorted(issues, key=lambda issue: issue.number, reverse=True)]

    @override
    async def count_by_state(self, repo_id: uuid.UUID, state: IssueState) -> int:
        """Count issues in a repository by state."""
        return sum(1 for issue in self.items.values() if issue.repo_id == repo_id and issue.state == state)

    @override
    async def next_number(self, repo_id: uuid.UUID) -> int:
        """Get the next issue number for a repository."""
        numbers = [issue.number for issue in self.items.values() if issue.repo_id == repo_id]
        return (max(numbers) if numbers else 0) + 1


class FakePullRequestStore(FakeCrudStore[PullRequest], PullRequestStore):
    """In-memory pull request store."""

    entity_name = "PullRequest"

    def __init__(self, users: FakeUserStore | None = None, comment_store: FakeCommentStore | None = None) -> None:
        """Initialize the store."""
        super().__init__()
        self.users = users
        self.comment_store = comment_store

    def _hydrate(self, pr: PullRequest) -> PullRequest:
        """Populate the pull request's author and comments from the other fake stores."""
        if self.users is not None:
            author = self.users.items.get(pr.author_id)
            if author is not None:
                pr.author = author
        if self.comment_store is not None:
            pr.comments = self.comment_store.comments_for(pr.id)
        return pr

    @override
    async def add(self, obj: PullRequest) -> None:
        """Add a pull request, applying the has_merged default."""
        obj.has_merged = bool(obj.has_merged)
        self.persist(obj)
        self._hydrate(obj)

    @override
    async def get_by_number(self, repo_id: uuid.UUID, number: int) -> PullRequest:
        """Get a pull request by repository id and number, raising when absent."""
        pr = next(
            (pr for pr in self.items.values() if pr.repo_id == repo_id and pr.number == number),
            None,
        )
        if pr is None:
            raise PullRequestNotFoundError
        return self._hydrate(pr)

    @override
    async def list_by_repo(self, repo_id: uuid.UUID, state: IssueState | None = None) -> list[PullRequest]:
        """List pull requests for a repository, newest first."""
        pull_requests = [pr for pr in self.items.values() if pr.repo_id == repo_id]
        if state is not None:
            pull_requests = [pr for pr in pull_requests if pr.state == state]
        return [self._hydrate(pr) for pr in sorted(pull_requests, key=lambda pr: pr.number, reverse=True)]

    @override
    async def count_by_state(self, repo_id: uuid.UUID, state: IssueState) -> int:
        """Count pull requests in a repository by state."""
        return sum(1 for pr in self.items.values() if pr.repo_id == repo_id and pr.state == state)

    @override
    async def count_by_states(self, repo_id: uuid.UUID, states: list[IssueState]) -> int:
        """Count pull requests in a repository matching any of the given states."""
        return sum(1 for pr in self.items.values() if pr.repo_id == repo_id and pr.state in states)

    @override
    async def next_number(self, repo_id: uuid.UUID) -> int:
        """Get the next pull request number for a repository."""
        numbers = [pr.number for pr in self.items.values() if pr.repo_id == repo_id]
        return (max(numbers) if numbers else 0) + 1


class FakeStarStore(FakeCrudStore[Star], StarStore):
    """In-memory star store."""

    entity_name = "Star"

    def __init__(self, users: FakeUserStore | None = None) -> None:
        """Initialize the store."""
        super().__init__()
        self.users = users

    def _hydrate(self, star: Star) -> Star:
        """Populate the star's user from the fake user store."""
        if self.users is not None:
            user = self.users.items.get(star.user_id)
            if user is not None:
                star.user = user
        return star

    @override
    async def get_by_user_and_repo(self, user_id: uuid.UUID, repo_id: uuid.UUID) -> Star | None:
        """Get a star for a user and repository, if it exists."""
        return next(
            (star for star in self.items.values() if star.user_id == user_id and star.repo_id == repo_id),
            None,
        )

    @override
    async def list_by_repo(self, repo_id: uuid.UUID, offset: int = 0, limit: int = 100) -> list[Star]:
        """List stars for a repository, newest first."""
        stars = [star for star in self.items.values() if star.repo_id == repo_id]
        stars.sort(key=lambda star: star.created_at or datetime.min.replace(tzinfo=UTC), reverse=True)
        return [self._hydrate(star) for star in stars[offset : offset + limit]]

    @override
    async def list_by_user(self, user_id: uuid.UUID, offset: int = 0, limit: int = 100) -> list[Star]:
        """List repositories starred by a user, newest first."""
        stars = [star for star in self.items.values() if star.user_id == user_id]
        stars.sort(key=lambda star: star.created_at or datetime.min.replace(tzinfo=UTC), reverse=True)
        return stars[offset : offset + limit]

    @override
    async def count_by_repo(self, repo_id: uuid.UUID) -> int:
        """Count stars for a repository."""
        return sum(1 for star in self.items.values() if star.repo_id == repo_id)

    @override
    async def count_by_repos(self, repo_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Count stars for multiple repositories, keyed by repository id."""
        return {repo_id: sum(1 for star in self.items.values() if star.repo_id == repo_id) for repo_id in repo_ids}


class FakeWatcherStore(FakeCrudStore[Watcher], WatcherStore):
    """In-memory watcher store."""

    entity_name = "Watcher"

    def __init__(self, users: FakeUserStore | None = None) -> None:
        """Initialize the store."""
        super().__init__()
        self.users = users

    def _hydrate(self, watcher: Watcher) -> Watcher:
        """Populate the watcher's user from the fake user store."""
        if self.users is not None:
            user = self.users.items.get(watcher.user_id)
            if user is not None:
                watcher.user = user
        return watcher

    @override
    async def get_by_user_and_repo(self, user_id: uuid.UUID, repo_id: uuid.UUID) -> Watcher | None:
        """Get a watcher for a user and repository, if it exists."""
        return next(
            (watcher for watcher in self.items.values() if watcher.user_id == user_id and watcher.repo_id == repo_id),
            None,
        )

    @override
    async def list_by_repo(self, repo_id: uuid.UUID, offset: int = 0, limit: int = 100) -> list[Watcher]:
        """List watchers for a repository, newest first."""
        watchers = [watcher for watcher in self.items.values() if watcher.repo_id == repo_id]
        watchers.sort(key=lambda watcher: watcher.created_at or datetime.min.replace(tzinfo=UTC), reverse=True)
        return [self._hydrate(watcher) for watcher in watchers[offset : offset + limit]]

    @override
    async def count_by_repo(self, repo_id: uuid.UUID) -> int:
        """Count watchers for a repository."""
        return sum(1 for watcher in self.items.values() if watcher.repo_id == repo_id)


class FakeCommentStore(FakeCrudStore[Comment], CommentStore):
    """In-memory comment store."""

    @override
    async def list_by_issue(self, issue_id: uuid.UUID) -> list[Comment]:
        """Read hydrated comments for one discussion."""
        return sorted(
            [
                self._hydrate(comment)
                for comment in self.items.values()
                if comment.issue_id == issue_id and comment.reply_to is None and comment.pull_request_comment is None
            ],
            key=lambda comment: (comment.created_at, comment.id),
        )

    entity_name = "Comment"

    def __init__(
        self,
        users: FakeUserStore | None = None,
        issues: FakeIssueStore | None = None,
        pull_requests: FakePullRequestStore | None = None,
    ) -> None:
        """Initialize the store."""
        super().__init__()
        self.users = users
        self.issues = issues
        self.pull_requests = pull_requests
        self.repository: FakeRepositoryStore | None = None
        self.reaction_items: dict[tuple[uuid.UUID, uuid.UUID, str], CommentReaction] = {}

    def _hydrate(self, comment: Comment) -> Comment:
        """Populate the comment's author and issue from the other fake stores."""
        if self.users is not None:
            author = self.users.items.get(comment.author_id)
            if author is not None:
                comment.author = author
        issue = None
        if self.issues is not None:
            issue = self.issues.items.get(comment.issue_id)
        if issue is None and self.pull_requests is not None:
            issue = self.pull_requests.items.get(comment.issue_id)
        if issue is not None:
            comment.issue = issue
        return comment

    @override
    async def find(self, primary_key: uuid.UUID) -> Comment | None:
        """Find a comment by id, hydrating its relationships."""
        comment = self.items.get(primary_key)
        return self._hydrate(comment) if comment is not None else None

    @override
    async def add(self, obj: Comment) -> None:
        """Add a comment and populate its relationships."""
        self.persist(obj)
        self._hydrate(obj)

    @override
    async def delete(self, obj: Comment) -> None:
        """Mirror database cascades for a comment thread and its review anchor."""
        for child in list(self.items.values()):
            if child.reply_to == obj.id:
                await self.delete(child)
        if obj.pull_request_comment is not None:
            link = obj.pull_request_comment
            link.review.comments.remove(link)
        if obj.parent is not None:
            obj.parent.replies.remove(obj)
        await super().delete(obj)

    def comments_for(self, issue_id: uuid.UUID) -> list[Comment]:
        """Return hydrated comments for an issue, oldest first."""
        comments = [comment for comment in self.items.values() if comment.issue_id == issue_id]
        comments.sort(key=lambda comment: comment.created_at or datetime.min.replace(tzinfo=UTC))
        return [self._hydrate(comment) for comment in comments]

    @override
    async def context(self, comment: Comment) -> tuple[Issue, Repository]:
        issue = self._hydrate(comment).issue
        assert self.repository is not None
        return issue, await self.repository.get(issue.repo_id)

    @override
    async def reactions(self, comment_id: uuid.UUID) -> list[CommentReaction]:
        return [reaction for reaction in self.reaction_items.values() if reaction.comment_id == comment_id]

    @override
    async def set_reaction(self, comment_id: uuid.UUID, user_id: uuid.UUID, emoji: str, *, enabled: bool) -> bool:
        key = (comment_id, user_id, emoji)
        if not enabled:
            self.reaction_items.pop(key, None)
            return False
        if key in self.reaction_items:
            return False
        self.reaction_items[key] = CommentReaction(comment_id=comment_id, user_id=user_id, emoji=emoji)
        return True


class FakeReleaseStore(FakeCrudStore[Release], ReleaseStore):
    """In-memory release store."""

    entity_name = "Release"

    def __init__(self, users: FakeUserStore | None = None) -> None:
        """Initialize the store."""
        super().__init__()
        self.users = users

    def _hydrate(self, release: Release) -> Release:
        """Populate the release's author from the fake user store."""
        if self.users is not None:
            author = self.users.items.get(release.author_id)
            if author is not None:
                release.author = author
        return release

    @override
    async def add(self, obj: Release) -> None:
        """Add a release and populate its relationships."""
        self.persist(obj)
        self._hydrate(obj)

    def releases_for(self, repo_id: uuid.UUID) -> list[Release]:
        """Return hydrated releases for a repository, newest first."""
        releases = [release for release in self.items.values() if release.repo_id == repo_id]
        releases.sort(key=lambda release: release.created_at or datetime.min.replace(tzinfo=UTC), reverse=True)
        return [self._hydrate(release) for release in releases]


class FakeActivityStore(FakeCrudStore[Activity], ActivityStore):
    """In-memory activity store."""

    entity_name = "Activity"

    @override
    async def list_pull_request_events(self, repo_id: uuid.UUID, number: int) -> list[Activity]:
        """Read only state events belonging to this pull request, oldest first."""
        return [
            self._hydrate(activity)
            for activity in reversed(self._sorted())
            if activity.repo_id == repo_id
            and activity.target_type == ActivityTargetType.PULL_REQUEST
            and activity.target_number == number
            and activity.kind
            in (ActivityKind.PULL_REQUEST_MERGE, ActivityKind.PULL_REQUEST_CLOSE, ActivityKind.PULL_REQUEST_REOPEN)
        ]

    @override
    async def list_in_period(self, repo_id: uuid.UUID, start: datetime, end: datetime) -> list[Activity]:
        """List all events in the inclusive period for a repository."""
        return [
            self._hydrate(activity)
            for activity in self._sorted()
            if activity.repo_id == repo_id and start <= activity.created_at <= end
        ]

    def __init__(self, users: FakeUserStore | None = None, repository: FakeRepositoryStore | None = None) -> None:
        """Initialize the store."""
        super().__init__()
        self.users = users
        self.repository = repository

    @override
    async def list_feed(self, user_id: uuid.UUID, offset: int = 0, limit: int = 50) -> list[Activity]:
        """List personalized events using the fake repository and star stores."""
        if self.repository is None:
            return []
        repo_ids = {repo.id for repo in self.repository.items.values() if repo.owner_id == user_id}
        if self.repository.stores is not None:
            repo_ids.update(
                star.repo_id for star in self.repository.stores.stars.items.values() if star.user_id == user_id
            )
        if not repo_ids:
            return []
        activities = [
            activity
            for activity in self._sorted()
            if activity.repo_id in repo_ids and activity.kind != ActivityKind.REACTION
        ]
        return [self._hydrate(activity) for activity in activities[offset : offset + limit]]

    @override
    async def get_target_previews(self, activities: list[Activity]) -> dict[uuid.UUID, ActivityTargetPreview]:
        """Build feed previews from the fake issue, pull request, and comment stores."""
        if self.repository is None or self.repository.stores is None:
            return {}
        stores = self.repository.stores
        issues = {
            (issue.repo_id, issue.number, issue.kind): issue
            for issue in [*stores.issues.items.values(), *stores.pull_requests.items.values()]
        }
        previews = {}
        for activity in activities:
            issue = issues.get((activity.repo_id, activity.target_number, activity.target_type))
            if issue is None:
                continue
            body = issue.body
            if activity.kind in (ActivityKind.COMMENT, ActivityKind.COMMENT_EDIT, ActivityKind.REACTION):
                comment = stores.comments.items.get(activity.comment_id) if activity.comment_id else None
                body = comment.body if comment is not None and comment.issue_id == issue.id else None
            previews[activity.id] = ActivityTargetPreview(
                body=body[:4000] if body else None,
                body_truncated=bool(body and len(body) > 4000),
                state=issue.state,
                comments_count=sum(comment.issue_id == issue.id for comment in stores.comments.items.values()),
            )
        return previews

    def _hydrate(self, activity: Activity) -> Activity:
        """Populate the activity's actor and repository from the other fake stores."""
        if self.users is not None:
            actor = self.users.items.get(activity.actor_id)
            if actor is not None:
                activity.actor = actor
        if self.repository is not None and activity.repo_id is not None:
            repo = self.repository.items.get(activity.repo_id)
            if repo is not None:
                activity.repo = repo
        return activity

    @override
    async def add(self, obj: Activity) -> None:
        """Add an activity and populate its relationships."""
        self.persist(obj)
        self._hydrate(obj)

    def _sorted(self) -> list[Activity]:
        return sorted(
            self.items.values(),
            key=lambda activity: activity.created_at or datetime.min.replace(tzinfo=UTC),
            reverse=True,
        )

    @override
    async def list_recent(self, offset: int = 0, limit: int = 50) -> list[Activity]:
        """List recent activity across all repositories, newest first."""
        activities = [
            activity
            for activity in self._sorted()
            if activity.kind not in (ActivityKind.REACTION, *AGENT_ACTIVITY_KINDS)
        ]
        return [self._hydrate(activity) for activity in activities[offset : offset + limit]]

    @override
    async def list_by_repo(self, repo_id: uuid.UUID, offset: int = 0, limit: int = 50) -> list[Activity]:
        """List activity for a repository, newest first."""
        activities = [
            activity
            for activity in self._sorted()
            if activity.repo_id == repo_id and activity.kind != ActivityKind.REACTION
        ]
        return [self._hydrate(activity) for activity in activities[offset : offset + limit]]


class FakeReviewStore(ReviewStore):
    """In-memory reviews and per-user workspaces."""

    def __init__(self, comments: FakeCommentStore) -> None:
        """Share the regular comment store with issue discussions."""
        self.comments = comments
        self.reviews = FakeCrudStore[PullRequestReview]()
        self.workspaces: dict[tuple[uuid.UUID, uuid.UUID], PullRequestReviewWorkspace] = {}

    @override
    async def list_reviews(self, pull_request_id: uuid.UUID) -> list[PullRequestReview]:
        """List only submitted reviews for a pull request."""
        return [review for review in self.reviews.items.values() if review.pull_request_id == pull_request_id]

    @override
    async def get_review(self, pull_request_id: uuid.UUID, review_id: uuid.UUID) -> PullRequestReview | None:
        """Find published reviews within the requested PR."""
        review = self.reviews.items.get(review_id)
        return review if review is not None and review.pull_request_id == pull_request_id else None

    @override
    async def add_reply(self, reply: Comment) -> None:
        """Persist a reply in the regular comment store."""
        self.comments.persist(reply)

    @override
    async def workspace(
        self, pull_request_id: uuid.UUID, author_id: uuid.UUID, *, for_update: bool = False
    ) -> PullRequestReviewWorkspace:
        """Find a private workspace or return an empty one."""
        workspace = PullRequestReviewWorkspace(pull_request_id=pull_request_id, author_id=author_id, reviewed_paths=[])
        if for_update:
            return self.workspaces.setdefault((pull_request_id, author_id), workspace)
        return self.workspaces.get((pull_request_id, author_id)) or workspace

    @override
    async def save_workspace(self, workspace: PullRequestReviewWorkspace) -> None:
        """Save private state under the pull request and author."""
        self.workspaces[workspace.pull_request_id, workspace.author_id] = workspace

    @override
    async def submit(self, review: PullRequestReview, workspace: PullRequestReviewWorkspace) -> None:
        """Publish all review comments and clear the draft together."""
        self.reviews.persist(review)
        for link in review.comments:
            self.comments.persist(link.comment)
            link.comment_id = link.comment.id
            link.review_id = review.id
        workspace.draft = None
        await self.save_workspace(workspace)


class FakeAuthorizationStore(AuthorizationStore):
    """In-memory authorization facts with production-equivalent revocation."""

    def __init__(self, organizations: FakeOrganizationStore, repositories: FakeRepositoryStore) -> None:
        self.repositories = repositories
        self.items: dict[uuid.UUID, AccessEntity] = {}
        self.organizations = organizations

    @override
    async def enforcer(self, user_id: uuid.UUID | None, domains: list[str]) -> casbin.AsyncEnforcer:
        """Exercise the real AsyncEnforcer with in-memory policy storage in unit tests."""
        if user_id is None:
            return await policy_enforcer()
        repositories = [
            repo for repo in self.repositories.items.values() if repository_domain(repo.owner_id, repo.id) in domains
        ]
        grants = await self.scope_grants(user_id, repositories)
        for organization in self.organizations.items.values():
            if owner_domain(organization.id) in domains:
                grants.extend(await self.organization_grants(user_id, organization.id))
        return await scoped_enforcer(grants)

    @override
    async def audience_enforcer(self, user_ids: list[uuid.UUID], domains: list[str]) -> casbin.AsyncEnforcer:
        """Combine current candidate relationships into the real async policy model."""
        repositories = [
            repo for repo in self.repositories.items.values() if repository_domain(repo.owner_id, repo.id) in domains
        ]
        grants = [grant for user_id in user_ids for grant in await self.scope_grants(user_id, repositories)]
        return await scoped_enforcer(grants)

    async def organization_grants(self, user_id: uuid.UUID, organization_id: uuid.UUID) -> list[ScopeGrant]:
        """Model organization relationship records without involving a real adapter or database."""
        domain = owner_domain(organization_id)
        return [
            (f"user:{user_id}", "org_admin" if member.is_admin else "org_member", scope)
            for member in await self.members(organization_id)
            if member.user_id == user_id
            for scope in (domain, f"{domain}/*")
        ]

    async def scope_grants(self, user_id: uuid.UUID, repositories: list[Repository]) -> list[ScopeGrant]:
        """Expose current membership edges to Casbin, preserving organization boundaries."""
        subject = f"user:{user_id}"
        grants: list[ScopeGrant] = []
        for repository in repositories:
            domain = repository_domain(repository.owner_id, repository.id)
            members = await self.members(repository.owner_id)
            member = next((item for item in members if item.user_id == user_id), None)
            if member is not None:
                role = "org_admin" if member.is_admin else "org_member"
                parent = owner_domain(repository.owner_id)
                grants.extend([(subject, role, parent), (subject, role, f"{parent}/*")])
            teams = {team.id for team in await self.teams(repository.owner_id)}
            for collaborator in await self.collaborators(repository.id):
                if collaborator.user_id == user_id:
                    grants.append((subject, collaborator.role, domain))
                elif (
                    member is not None
                    and collaborator.team_id is not None
                    and collaborator.team_id in teams
                    and any(item.user_id == user_id for item in await self.team_members(collaborator.team_id))
                ):
                    team = f"team:{collaborator.team_id}"
                    grants.extend(
                        [(subject, team, f"{owner_domain(repository.owner_id)}/*"), (team, collaborator.role, domain)]
                    )
        return list(dict.fromkeys(grants))

    @override
    async def members(self, organization_id: uuid.UUID, *, for_update: bool = False) -> list[OrganizationMember]:
        del for_update
        return [
            item
            for item in self.items.values()
            if isinstance(item, OrganizationMember) and item.organization_id == organization_id
        ]

    @override
    async def teams(self, organization_id: uuid.UUID) -> list[Team]:
        return [
            item for item in self.items.values() if isinstance(item, Team) and item.organization_id == organization_id
        ]

    @override
    async def team_members(self, team_id: uuid.UUID) -> list[TeamMember]:
        return [item for item in self.items.values() if isinstance(item, TeamMember) and item.team_id == team_id]

    @override
    async def collaborators(self, repository_id: uuid.UUID) -> list[RepositoryCollaborator]:
        return [
            item
            for item in self.items.values()
            if isinstance(item, RepositoryCollaborator) and item.repository_id == repository_id
        ]

    @override
    async def save(self, entity: AccessEntity) -> None:
        if entity.id is None:
            entity.id = uuid.uuid4()
        if isinstance(entity, Team):
            entity.created_at = entity.created_at or datetime.now(UTC)
            entity.updated_at = datetime.now(UTC)
        self.items[entity.id] = entity

    @override
    async def remove(self, entity: AccessEntity) -> None:
        if isinstance(entity, OrganizationMember):
            team_ids = {team.id for team in await self.teams(entity.organization_id)}
            self.items = {
                key: item
                for key, item in self.items.items()
                if not (isinstance(item, TeamMember) and item.team_id in team_ids and item.user_id == entity.user_id)
            }
        if isinstance(entity, Team):
            self.items = {
                key: item
                for key, item in self.items.items()
                if not (isinstance(item, (TeamMember, RepositoryCollaborator)) and item.team_id == entity.id)
            }
        self.items.pop(entity.id, None)

    @override
    async def create_organization(self, organization: Organization, user_id: uuid.UUID) -> None:
        await self.organizations.add(organization)
        await self.save(OrganizationMember(organization_id=organization.id, user_id=user_id, is_admin=True))


class FakePersonalAccessTokenStore(FakeCrudStore[PersonalAccessToken], PersonalAccessTokenStore):
    """In-memory token lifecycle and authentication rate-limit storage."""

    @override
    async def find_by_key_id(self, key_id: str) -> PersonalAccessToken | None:
        return next((token for token in self.items.values() if token.key_id == key_id), None)

    @override
    async def list_by_owner(self, owner_id: uuid.UUID) -> list[PersonalAccessToken]:
        return [token for token in self.items.values() if token.owner_id == owner_id]

    @override
    async def issue(self, token: PersonalAccessToken, replacing: PersonalAccessToken | None = None) -> bool:
        if await self.find_by_key_id(token.key_id) is not None:
            return False
        self.persist(token)
        if replacing is not None:
            replacing.revoked_at = token.created_at
            replacing.revoked_reason = "Rotated"
        return True

    @override
    async def reserve_authentication(self, token: PersonalAccessToken, now: datetime) -> bool:
        if token.revoked_at is not None:
            return False
        if (
            token.authentication_window_start is None
            or token.authentication_window_start <= now - AUTHENTICATION_WINDOW
        ):
            token.authentication_window_start = now
            token.authentication_attempts = 0
        if token.authentication_attempts >= AUTHENTICATION_LIMIT:
            return False
        token.authentication_attempts += 1
        return True


class FakeNotificationStore(FakeCrudStore[Notification], NotificationStore):
    """In-memory inbox, including recipient and privacy rules."""

    def __init__(self, repository: FakeRepositoryStore) -> None:
        super().__init__()
        self.repository = repository
        self.email_preferences: dict[uuid.UUID, bool] = {}
        self.repository_preferences: dict[tuple[uuid.UUID, uuid.UUID], list[str]] = {}
        self.muted: set[tuple[uuid.UUID, uuid.UUID, str]] = set()
        self.subscribed: set[tuple[uuid.UUID, uuid.UUID, str]] = set()

    @override
    async def delivery_preferences(
        self, user_ids: list[uuid.UUID], activity: Activity
    ) -> dict[uuid.UUID, NotificationDeliveryPreference]:
        assert activity.repo_id is not None
        return {
            user_id: NotificationDeliveryPreference(
                categories=await self.categories(user_id, activity.repo_id),
                muted=(activity.repo_id, notification_thread(activity)) in await self.muted_threads(user_id),
                email=await self.email_enabled(user_id),
            )
            for user_id in user_ids
        }

    @override
    async def add_many(self, notifications: list[Notification]) -> None:
        for notification in notifications:
            self.persist(notification)

    @override
    async def audience(self, activity: Activity, mentions: set[str]) -> list[tuple[User, str]]:
        stores = self.repository.stores
        assert stores is not None
        assert activity.repo_id is not None
        repo = self.repository.items[activity.repo_id]
        reasons = {repo.owner_id: "subscribed"}
        reasons.update(
            {watcher.user_id: "subscribed" for watcher in stores.watchers.items.values() if watcher.repo_id == repo.id}
        )
        reasons.update(
            {
                user_id: "participating"
                for user_id, repo_id, thread in self.subscribed
                if repo_id == repo.id and thread == notification_thread(activity)
            }
        )
        issue = next(
            (
                issue
                for issue in [*stores.issues.items.values(), *stores.pull_requests.items.values()]
                if issue.repo_id == repo.id and issue.number == activity.target_number
            ),
            None,
        )
        if issue is not None:
            reasons.update(
                {
                    comment.author_id: "participating"
                    for comment in stores.comments.items.values()
                    if comment.issue_id == issue.id
                }
            )
            reasons[issue.author_id] = "author"
        if (
            activity.kind == "reaction"
            and activity.comment_id is not None
            and activity.comment_id in stores.comments.items
        ):
            reasons[stores.comments.items[activity.comment_id].author_id] = "reaction"
        reasons.update({user.id: "mentioned" for user in stores.users.items.values() if user.lower_name in mentions})
        return [
            (user, reasons[user.id])
            for user in stores.users.items.values()
            if user.id in reasons and user.id != activity.actor_id and user.is_active
        ]

    async def _visible(self, repository: Repository, user: User) -> bool:
        stores = self.repository.stores
        assert stores is not None
        domain = repository_domain(repository.owner_id, repository.id)
        parent = owner_domain(repository.owner_id)
        enforcer = await stores.authorization.enforcer(user.id, [domain, parent, f"{parent}/*"])
        return enforcer.enforce(
            Actor(f"user:{user.id}", bool(user.is_active), bool(user.is_superuser)),
            Resource(domain, f"user:{repository.owner_id}", not repository.is_private),
            "repository:read",
            "account",
        )

    @override
    async def list_for_user(self, user: User, ids: list[uuid.UUID] | None = None) -> list[Notification]:
        return sorted(
            [
                n
                for n in self.items.values()
                if n.user_id == user.id
                and (ids is None or n.id in ids)
                and (n.activity.repo is None or await self._visible(n.activity.repo, user))
            ],
            key=lambda n: n.created_at,
            reverse=True,
        )

    @override
    async def page(self, user: User, filters: NotificationFilter) -> NotificationPage:
        notifications = await self.list_for_user(user)
        base = [n for n in notifications if n.is_archived == (filters.view == "archived")]
        reasons: dict[str, int] = {}
        repos: dict[str, int] = {}
        visible = []
        for n in base:
            repo = n.activity.repo
            repository = f"{repo.owner.name}/{repo.name}" if repo is not None else "Agents"
            reasons[n.reason] = reasons.get(n.reason, 0) + 1
            repos[repository] = repos.get(repository, 0) + 1
            if filters.read == "unread" and n.is_read and n.id != filters.focus:
                continue
            if (filters.reason and n.reason != filters.reason) or (filters.repo and repository != filters.repo):
                continue
            text = f"{n.activity.title} {repository} {n.activity.target_number or ''}".lower()
            if filters.query.strip().lower() not in text:
                continue
            visible.append(n)
        return NotificationPage(
            visible[filters.offset : filters.offset + filters.limit],
            len(visible),
            sum(not n.is_read and not n.is_archived for n in notifications),
            sum(not n.is_archived for n in notifications),
            sum(n.is_archived for n in notifications),
            repos,
            reasons,
        )

    @override
    async def mark_all_read(self, user: User) -> None:
        for n in await self.list_for_user(user):
            if not n.is_archived:
                n.is_read = True

    @override
    async def archive_repository(self, user: User, repo_id: uuid.UUID) -> None:
        for n in await self.list_for_user(user):
            if n.activity.repo_id == repo_id:
                n.is_read = True
                n.is_archived = True

    @override
    async def email_enabled(self, user_id: uuid.UUID) -> bool:
        return self.email_preferences.get(user_id, False)

    @override
    async def set_email(self, user_id: uuid.UUID, enabled: bool) -> None:
        self.email_preferences[user_id] = enabled

    @override
    async def categories(self, user_id: uuid.UUID, repo_id: uuid.UUID) -> list[str]:
        return self.repository_preferences.get((user_id, repo_id), list(REPOSITORY_NOTIFICATION_CATEGORIES))

    @override
    async def set_categories(self, user_id: uuid.UUID, repo_id: uuid.UUID, categories: list[str]) -> None:
        self.repository_preferences[(user_id, repo_id)] = categories

    @override
    async def muted_threads(self, user_id: uuid.UUID) -> set[tuple[uuid.UUID, str]]:
        return {(repo_id, thread) for owner_id, repo_id, thread in self.muted if owner_id == user_id}

    @override
    async def set_muted(self, user_id: uuid.UUID, activity: Activity, muted: bool) -> None:
        assert activity.repo_id is not None
        key = (user_id, activity.repo_id, notification_thread(activity))
        if muted:
            self.muted.add(key)
            self.subscribed.discard(key)
        else:
            self.muted.discard(key)
            self.subscribed.add(key)


class FakeAgentCredentialStore(AgentCredentialStore):
    """In-memory provider connections with plaintext fakes for tests."""

    def __init__(self) -> None:
        """Initialize connections."""
        self.items: dict[tuple[uuid.UUID, str], AgentCredential] = {}

    @override
    async def list_for_user(self, user_id: uuid.UUID) -> list[AgentCredential]:
        return sorted(
            (item for (owner, _), item in self.items.items() if owner == user_id),
            key=lambda item: item.provider,
        )

    @override
    async def connection(self, user_id: uuid.UUID, provider: str, *, lock: bool = False) -> AgentCredential | None:
        return self.items.get((user_id, provider))

    @override
    async def save_secret(self, user_id: uuid.UUID, provider: str, label: str, secret: str) -> AgentCredential:
        return await self.save(user_id, provider, label, secret)

    @override
    async def save(
        self,
        user_id: uuid.UUID,
        provider: str,
        label: str,
        secret: str | None,
    ) -> AgentCredential:
        existing = self.items.get((user_id, provider))
        connection = AgentCredential(
            id=existing.id if existing else uuid.uuid4(),
            user_id=user_id,
            provider=provider,
            label=label,
            base_url=None,
            encrypted_secret=secret,
        )
        self.items[(user_id, provider)] = connection
        return connection

    @override
    async def remove(self, user_id: uuid.UUID, provider: str) -> None:
        self.items.pop((user_id, provider), None)

    @override
    def decrypt(self, connection: AgentCredential) -> str | None:
        return connection.encrypted_secret


class FakeAgentConversationStore(AgentConversationStore):
    """Minimal in-memory conversation store for service tests."""

    def __init__(self) -> None:
        """Initialize conversations and deletions."""
        self.items: dict[uuid.UUID, AgentConversation] = {}
        self.deleted: list[AgentConversation] = []

    def seed(self, conversation: AgentConversation) -> None:
        """Store a conversation directly."""
        conversation.pinned = conversation.pinned or False
        conversation.archived = conversation.archived or False
        self.items[conversation.id] = conversation

    @override
    async def find(self, primary_key: uuid.UUID) -> AgentConversation | None:
        return self.items.get(primary_key)

    @override
    async def get(self, primary_key: uuid.UUID) -> AgentConversation:
        conversation = self.items.get(primary_key)
        if conversation is None:
            raise NotFoundError("Agent conversation not found")
        return conversation

    @override
    async def get_all(self, offset: int = 0, limit: int = 100) -> list[AgentConversation]:
        return list(self.items.values())[offset : offset + limit]

    @override
    async def count(self) -> int:
        return len(self.items)

    @override
    async def add(self, obj: AgentConversation) -> None:
        now = datetime.now(UTC)
        obj.created_at = obj.created_at or now
        obj.updated_at = obj.updated_at or now
        obj.pinned = obj.pinned or False
        obj.archived = obj.archived or False
        self.items[obj.id] = obj

    @override
    async def update(self, obj: AgentConversation, new_data: dict[str, Any] | None = None) -> None:
        for key, value in (new_data or {}).items():
            setattr(obj, key, value)
        self.items[obj.id] = obj

    @override
    async def delete(self, obj: AgentConversation) -> None:
        self.items.pop(obj.id, None)
        self.deleted.append(obj)

    @override
    async def refresh(self, obj: AgentConversation) -> None:
        return None

    @override
    async def conversations(self, user_id: uuid.UUID) -> list[AgentConversation]:
        return [conversation for conversation in self.items.values() if conversation.user_id == user_id]


class FakeAgentEnvironmentStore(AgentEnvironmentStore):
    """In-memory environments and repository memberships for service tests."""

    def __init__(self, repositories: FakeRepositoryStore) -> None:
        self.items: dict[uuid.UUID, AgentEnvironment] = {}
        self.members: dict[uuid.UUID, list[uuid.UUID]] = {}
        self.repository_store = repositories

    def seed(self, environment: AgentEnvironment, repositories: list[uuid.UUID] | None = None) -> None:
        self.items[environment.id] = environment
        self.members[environment.id] = list(repositories or [])

    @override
    async def find(self, primary_key: uuid.UUID) -> AgentEnvironment | None:
        return self.items.get(primary_key)

    @override
    async def get(self, primary_key: uuid.UUID) -> AgentEnvironment:
        environment = self.items.get(primary_key)
        if environment is None:
            raise NotFoundError("Agent environment not found")
        return environment

    @override
    async def get_all(self, offset: int = 0, limit: int = 100) -> list[AgentEnvironment]:
        return list(self.items.values())[offset : offset + limit]

    @override
    async def count(self) -> int:
        return len(self.items)

    @override
    async def add(self, obj: AgentEnvironment) -> None:
        self.items[obj.id] = obj
        self.members.setdefault(obj.id, [])

    @override
    async def update(self, obj: AgentEnvironment, new_data: dict[str, Any] | None = None) -> None:
        for key, value in (new_data or {}).items():
            setattr(obj, key, value)
        self.items[obj.id] = obj

    @override
    async def delete(self, obj: AgentEnvironment) -> None:
        self.items.pop(obj.id, None)
        self.members.pop(obj.id, None)

    @override
    async def refresh(self, obj: AgentEnvironment) -> None:
        return None

    @override
    async def environments(self, user_id: uuid.UUID) -> list[AgentEnvironment]:
        return [environment for environment in self.items.values() if environment.user_id == user_id]

    @override
    async def repositories(self, environment_id: uuid.UUID) -> list[uuid.UUID]:
        return list(self.members.get(environment_id, []))

    @override
    async def create_environment(self, environment: AgentEnvironment, repositories: list[uuid.UUID]) -> None:
        self.seed(environment, repositories)

    @override
    async def repository_names(self, environment_id: uuid.UUID) -> list[str]:
        members = [await self.repository_store.get(key) for key in await self.repositories(environment_id)]
        return [f"{repo.owner.name}/{repo.name}" for repo in members]


class FakeAgentTraceStore(AgentTraceStore):
    """In-memory attribution records keyed by run."""

    def __init__(self) -> None:
        self.items: dict[uuid.UUID, list[RepositoryTrace]] = {}

    @override
    async def save(self, run: AgentRun, conversation: AgentConversation, traces: list[RepositoryTrace]) -> None:
        self.items[run.id] = traces


class FakeAgentRunStore(AgentRunStore):
    """In-memory durable run store for service tests."""

    def __init__(self) -> None:
        """Initialize runs and active-run lookups."""
        self.items: dict[uuid.UUID, AgentRun] = {}
        self.active: dict[uuid.UUID, AgentRun] = {}

    @override
    async def find(self, primary_key: uuid.UUID) -> AgentRun | None:
        return self.items.get(primary_key)

    @override
    async def get(self, primary_key: uuid.UUID) -> AgentRun:
        run = self.items.get(primary_key)
        if run is None:
            raise NotFoundError("Agent run not found")
        return run

    @override
    async def get_all(self, offset: int = 0, limit: int = 100) -> list[AgentRun]:
        return list(self.items.values())[offset : offset + limit]

    @override
    async def count(self) -> int:
        return len(self.items)

    @override
    async def add(self, obj: AgentRun) -> None:
        now = datetime.now(UTC)
        obj.created_at = obj.created_at or now
        obj.updated_at = obj.updated_at or now
        self.items[obj.id] = obj

    @override
    async def update(self, obj: AgentRun, new_data: dict[str, Any] | None = None) -> None:
        for key, value in (new_data or {}).items():
            setattr(obj, key, value)
        obj.updated_at = datetime.now(UTC)
        self.items[obj.id] = obj

    @override
    async def delete(self, obj: AgentRun) -> None:
        self.items.pop(obj.id, None)

    @override
    async def refresh(self, obj: AgentRun) -> None:
        return None

    @override
    async def request(self, conversation_id: uuid.UUID, request_id: str) -> AgentRun | None:
        return next(
            (
                run
                for run in self.items.values()
                if run.conversation_id == conversation_id and run.request_id == request_id
            ),
            None,
        )

    @override
    async def create_run(self, agent_run: AgentRun) -> AgentRun:
        existing = await self.request(agent_run.conversation_id, agent_run.request_id)
        if existing is not None:
            return existing
        await self.add(agent_run)
        return agent_run

    @override
    async def start(self, run: AgentRun) -> None:
        if run.status in {"completed", "failed", "cancelled"}:
            return
        run.status = "running"
        await self.update(run)

    @override
    async def finish(self, run: AgentRun) -> None:
        run.status = "completed"
        run.finished_at = datetime.now(UTC)
        await self.update(run)

    @override
    async def fail(self, run: AgentRun, message: str) -> None:
        if run.status in {"completed", "failed", "cancelled"}:
            return
        run.status = "cancelled" if message == "RunCancelled" else "failed"
        run.error = message
        run.finished_at = datetime.now(UTC)
        await self.update(run)

    @override
    async def runs(self, conversation_id: uuid.UUID) -> list[AgentRun]:
        return [run for run in self.items.values() if run.conversation_id == conversation_id]

    @override
    async def active_run(self, conversation_id: uuid.UUID) -> AgentRun | None:
        if conversation_id in self.active:
            return self.active[conversation_id]
        return next(
            (
                run
                for run in self.items.values()
                if run.conversation_id == conversation_id and run.status in {"pending", "running"}
            ),
            None,
        )


class FakeAgentEventStore(AgentEventStore):
    """In-memory event journal, cancellation state, and live browser presence."""

    def __init__(self) -> None:
        self.events: dict[str, list[str]] = {}
        self.dedup: dict[tuple[str, str], str] = {}
        self.attempts: dict[tuple[str, int], int] = {}
        self.cancelled_runs: set[str] = set()
        self.cancel_waiters: dict[str, asyncio.Event] = {}
        self.watchers: dict[str, set[str]] = {}

    @override
    async def append(self, run_id: str, event_id: str, event: str) -> str:
        key = (run_id, event_id)
        if key in self.dedup:
            return self.dedup[key]
        stream_id = f"{len(self.events.get(run_id, [])) + 1}-0"
        self.events.setdefault(run_id, []).append(event)
        self.dedup[key] = stream_id
        return stream_id

    @override
    async def history(self, run_id: str) -> list[str]:
        return list(self.events.get(run_id, []))

    @override
    async def attempt(self, run_id: str, step: int) -> int:
        key = (run_id, step)
        self.attempts[key] = self.attempts.get(key, 0) + 1
        return self.attempts[key]

    @override
    async def cancel(self, run_id: str) -> None:
        self.cancelled_runs.add(run_id)
        self.cancel_waiters.setdefault(run_id, asyncio.Event()).set()

    @override
    async def cancelled(self, run_id: str) -> bool:
        return run_id in self.cancelled_runs

    @override
    async def wait_cancelled(self, run_id: str) -> bool:
        if run_id in self.cancelled_runs:
            return True
        await self.cancel_waiters.setdefault(run_id, asyncio.Event()).wait()
        return True

    @override
    async def watch(self, run_id: str, watcher_id: str) -> None:
        self.watchers.setdefault(run_id, set()).add(watcher_id)

    @override
    async def unwatch(self, run_id: str, watcher_id: str) -> None:
        watchers = self.watchers.get(run_id)
        if watchers is None:
            return
        watchers.discard(watcher_id)
        if not watchers:
            self.watchers.pop(run_id, None)

    @override
    async def watching(self, run_id: str) -> bool:
        return bool(self.watchers.get(run_id))


class FakeAgentInvocationClient:
    """In-memory durable submission transport for service and route tests."""

    def __init__(self) -> None:
        self.submissions: dict[uuid.UUID, str] = {}

    async def submit(self, run_id: uuid.UUID) -> str:
        invocation_id = f"invocation-{run_id}"
        self.submissions[run_id] = invocation_id
        return invocation_id


@dataclass
class FakeStores:
    """Container for the in-memory store fakes."""

    users: FakeUserStore
    issues: FakeIssueStore
    pull_requests: FakePullRequestStore
    reviews: FakeReviewStore
    repository: FakeRepositoryStore
    organizations: FakeOrganizationStore
    authorization: FakeAuthorizationStore
    personal_access_tokens: FakePersonalAccessTokenStore
    stars: FakeStarStore
    watchers: FakeWatcherStore
    comments: FakeCommentStore
    releases: FakeReleaseStore
    activity: FakeActivityStore
    notifications: FakeNotificationStore
    agent_conversations: FakeAgentConversationStore
    agent_credentials: FakeAgentCredentialStore
    agent_environments: FakeAgentEnvironmentStore
    agent_runs: FakeAgentRunStore
    agent_traces: FakeAgentTraceStore
    agent_invocations: FakeAgentInvocationClient
    agent_events: FakeAgentEventStore
    conversations: InMemoryConversationStore
    cache: FakeCacheClient
    blob: FakeBlobStorageClient
    redis: FakeRedisClient


@lru_cache(maxsize=1)
def _superuser_hashed_password() -> str:
    """Hash the superuser password once and reuse it across tests."""
    return get_password_hash(settings.FIRST_SUPERUSER_PASSWORD)


def build_fake_stores() -> FakeStores:
    """Create a fresh set of in-memory stores seeded with the superuser.

    Returns:
        The populated fake stores.
    """
    users = FakeUserStore()
    organizations = FakeOrganizationStore()
    repository = FakeRepositoryStore(users, organizations)
    issues = FakeIssueStore(users)
    pull_requests = FakePullRequestStore(users)
    comments = FakeCommentStore(users, issues, pull_requests)
    releases = FakeReleaseStore(users)
    comments.repository = repository
    issues.comment_store = comments
    pull_requests.comment_store = comments
    repository.release_store = releases
    users.persist(
        User(
            name=settings.FIRST_SUPERUSER.split("@")[0],
            lower_name=settings.FIRST_SUPERUSER.split("@")[0].lower(),
            display_name="Admin User",
            email=settings.FIRST_SUPERUSER,
            hashed_password=_superuser_hashed_password(),
            is_active=True,
            is_superuser=True,
        )
    )
    stores = FakeStores(
        users=users,
        issues=issues,
        pull_requests=pull_requests,
        reviews=FakeReviewStore(comments),
        repository=repository,
        organizations=organizations,
        authorization=FakeAuthorizationStore(organizations, repository),
        personal_access_tokens=FakePersonalAccessTokenStore(),
        stars=FakeStarStore(users),
        watchers=FakeWatcherStore(users),
        comments=comments,
        releases=releases,
        activity=FakeActivityStore(users, repository),
        notifications=FakeNotificationStore(repository),
        agent_conversations=FakeAgentConversationStore(),
        agent_credentials=FakeAgentCredentialStore(),
        agent_environments=FakeAgentEnvironmentStore(repository),
        agent_runs=FakeAgentRunStore(),
        agent_traces=FakeAgentTraceStore(),
        agent_invocations=FakeAgentInvocationClient(),
        agent_events=FakeAgentEventStore(),
        conversations=InMemoryConversationStore(),
        cache=FakeCacheClient(),
        blob=FakeBlobStorageClient(),
        redis=FakeRedisClient(),
    )
    repository.stores = stores
    return stores
