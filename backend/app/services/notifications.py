"""Activity delivery and notification center behavior."""

from __future__ import annotations

import logging
import re
import uuid
from html import escape
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

from app.clients.notifications import notification_thread
from app.config import settings
from app.entities.notifications import Notification
from app.exceptions import EmailDeliveryError, NotFoundError, RepositoryNotFoundError
from app.schemas.notifications import (
    NotificationCategory,
    NotificationFilter,
    NotificationPreferencesPublic,
    NotificationPublic,
    NotificationsPublic,
    RepositoryNotificationPreferences,
)

if TYPE_CHECKING:
    from fastapi import BackgroundTasks

    from app.clients.email import EmailClient
    from app.clients.notifications import NotificationStore
    from app.clients.repositories import RepositoryStore
    from app.entities.activity import Activity
    from app.entities.users import User
    from app.schemas.notifications import NotificationUpdate
    from app.services.authorization import AuthorizationService

logger = logging.getLogger(__name__)

_MENTION = re.compile(r"(?<![\w@/])@([a-zA-Z0-9][a-zA-Z0-9_-]*)(?![\w-])")


def mentioned_users(text: str) -> set[str]:
    """Find explicit handles, ignoring fenced code, inline code, URLs, and email addresses."""
    text = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`|https?://\S+", "", text)
    return {name.lower() for name in _MENTION.findall(text)}


def activity_url(activity: Activity) -> str:
    """Build an internal, encoded destination for an activity."""
    if activity.target_type == "agent_conversation" and activity.target_id is not None:
        return f"/agents?conversation={quote(str(activity.target_id), safe='')}"
    repo = activity.repo
    if repo is None:
        return "/notifications"
    path = f"/{quote(repo.owner.name, safe='')}/{quote(repo.name, safe='')}"
    if activity.target_type in ("issue", "pull_request") and activity.target_number is not None:
        path += f"/{'pulls' if activity.target_type == 'pull_request' else 'issues'}/{activity.target_number}"
    elif activity.target_type == "release":
        path += "/releases"
    if activity.comment_id is not None:
        path += f"#comment-{activity.comment_id}"
    return path


class NotificationService:
    """Deliver each event once per recipient and persist inbox actions."""

    def __init__(
        self,
        store: NotificationStore,
        repository_store: RepositoryStore | None,
        email_client: EmailClient,
        background_tasks: BackgroundTasks | None,
        authorization: AuthorizationService | None,
    ) -> None:
        """Bind persistence and the existing SMTP transport."""
        self.store = store
        self.authorization = authorization
        self.repository_store = repository_store
        self.email_client = email_client
        self.background_tasks = background_tasks

    async def notify(self, activity: Activity, text: str = "", previous_text: str = "") -> None:
        """Deliver to watchers and participants; prioritize new explicit mentions."""
        if activity.repo_id is None:
            await self._notify_actor(activity)
            return
        if self.repository_store is None or self.authorization is None:
            raise RuntimeError("Repository notifications require repository authorization")
        mentions = mentioned_users(text) - mentioned_users(previous_text)
        candidates = await self.store.audience(activity, mentions)
        repository = await self.repository_store.get(activity.repo_id)
        visible = {
            user.id for user in await self.authorization.visible_users(repository, [user for user, _ in candidates])
        }
        audience = [(user, reason) for user, reason in candidates if user.id in visible]
        preferences = await self.store.delivery_preferences([user.id for user, _ in audience], activity)
        deliveries = []
        for user, reason in audience:
            category = (
                NotificationCategory.MENTION
                if reason == "mentioned"
                else NotificationCategory.PULL
                if activity.target_type == "pull_request"
                else NotificationCategory.ISSUE
                if activity.target_type == "issue"
                else NotificationCategory.RELEASE
                if activity.target_type == "release"
                else NotificationCategory.REPOSITORY
            )
            preference = preferences[user.id]
            if category not in preference.categories:
                continue
            if preference.muted:
                continue
            notification = Notification(user_id=user.id, activity_id=activity.id, reason=reason, category=category)
            notification.activity = activity
            deliveries.append((user, notification, preference.email))
        await self.store.add_many([notification for _, notification, _ in deliveries])
        for user, notification, email in deliveries:
            self._schedule_email(user.email, activity, notification.id, email)

    async def _notify_actor(self, activity: Activity) -> None:
        """Keep personal activity in the same inbox while avoiding duplicate deliveries."""
        actor = activity.actor
        if actor is None or activity.id is None:
            return
        notification_id = uuid.uuid5(activity.id, f"notification:{actor.id}")
        if await self.store.find(notification_id) is not None:
            return
        notification = Notification(
            id=notification_id,
            user_id=actor.id,
            activity_id=activity.id,
            reason="agent",
            category=NotificationCategory.AGENT,
        )
        notification.activity = activity
        await self.store.add_many([notification])
        self._schedule_email(actor.email, activity, notification.id, await self.store.email_enabled(actor.id))

    def _schedule_email(self, email_to: str, activity: Activity, notification_id: uuid.UUID, enabled: bool) -> None:
        """Queue email only when the recipient opted in and delivery is configured."""
        if not settings.emails_enabled or not enabled:
            return
        subject, html = self._email_content(activity, notification_id)
        if self.background_tasks is None:
            self._send_email(email_to, subject, html)
            return
        self.background_tasks.add_task(self._send_email, email_to, subject, html)

    def _send_email(self, email_to: str, subject: str, html_content: str) -> None:
        """Deliver in the background without interrupting remaining notification tasks."""
        try:
            self.email_client.send_email(email_to, subject, html_content)
        except EmailDeliveryError as exc:
            logger.exception(
                "Notification email delivery failed: recipient=%r subject=%r error=%s", email_to, subject, exc
            )

    @staticmethod
    def _email_content(activity: Activity, notification_id: uuid.UUID) -> tuple[str, str]:
        """Snapshot content before the request session closes."""
        url = activity_url(activity)
        path, _, fragment = url.partition("#")
        separator = "&" if "?" in path else "?"
        url = f"{settings.FRONTEND_HOST.rstrip('/')}{path}{separator}from=notifications&n={notification_id}"
        if fragment:
            url += f"#{fragment}"
        title = " ".join((activity.title or activity.kind.replace("_", " ")).splitlines())
        repo = activity.repo
        subject = f"[GitEdge] {title}" if repo is None else f"[{repo.owner.name}/{repo.name}] {title}"
        actor = escape(activity.actor.name) if activity.actor is not None else "GitEdge"
        html = (
            f"<p>{actor}: {escape(activity.kind.replace('_', ' '))}</p>"
            f"<p>{escape(activity.title or '')}</p>"
            f'<p><a href="{escape(url, quote=True)}">View activity</a></p>'
            f'<p><a href="{escape(settings.FRONTEND_HOST.rstrip("/"), quote=True)}/settings?tab=notifications">Notification preferences</a></p>'
        )
        return subject, html

    async def list_notifications(
        self,
        user: User,
        *,
        view: Literal["inbox", "archived"] = "inbox",
        read: Literal["all", "unread"] = "all",
        reason: str = "",
        repo: str = "",
        query: str = "",
        offset: int = 0,
        limit: int = 50,
        focus: uuid.UUID | None = None,
    ) -> NotificationsPublic:
        """Filter a recipient's inbox and provide navigation counts."""
        page = await self.store.page(
            user,
            NotificationFilter(
                view=view, read=read, reason=reason, repo=repo, query=query, offset=offset, limit=limit, focus=focus
            ),
        )
        muted = await self.store.muted_threads(user.id)
        return NotificationsPublic(
            data=[self._public(n, muted) for n in page.entries],
            count=page.count,
            inbox_count=page.inbox_count,
            archived_count=page.archived_count,
            unread_count=page.unread_count,
            repository_counts=page.repository_counts,
            repositories=sorted(page.repository_counts),
            reasons=page.reasons,
        )

    @staticmethod
    def _public(n: Notification, muted: set[tuple[uuid.UUID, str]]) -> NotificationPublic:
        """Serialize an inbox row with its current destination and subscription."""
        activity = n.activity
        repo = activity.repo
        return NotificationPublic(
            id=n.id,
            repo_id=repo.id if repo is not None else None,
            repo=f"{repo.owner.name}/{repo.name}" if repo is not None else "Agents",
            number=activity.target_number,
            title=activity.title or activity.kind.replace("_", " "),
            kind=activity.kind,
            category=NotificationCategory(n.category),
            reason=n.reason,
            actor=activity.actor.name,
            url=activity_url(activity),
            created_at=n.created_at,
            is_read=n.is_read,
            is_archived=n.is_archived,
            unsubscribed=bool(repo is not None and (repo.id, notification_thread(activity)) in muted),
        )

    async def update(self, user: User, body: NotificationUpdate) -> None:
        """Validate ownership of the entire selection before applying any changes."""
        owned = {n.id: n for n in await self.store.list_for_user(user, body.ids)}
        if any(notification_id not in owned for notification_id in body.ids):
            raise NotFoundError(detail="Notification not found")
        for notification_id in set(body.ids):
            notification = owned[notification_id]
            if body.is_read is not None:
                notification.is_read = body.is_read
            if body.is_archived is not None:
                notification.is_archived = body.is_archived
                if body.is_archived:
                    notification.is_read = True
            await self.store.update(notification)
            if body.unsubscribed is not None and notification.activity.repo_id is not None:
                await self.store.set_muted(user.id, notification.activity, body.unsubscribed)

    async def mark_all_read(self, user: User) -> None:
        """Mark every inbox entry read, including entries outside the current page."""
        await self.store.mark_all_read(user)

    async def archive_repository(self, user: User, owner: str, name: str) -> None:
        """Clear every inbox entry for a repository, keeping it restorable."""
        await self.repository_preferences(user, owner, name)
        if self.repository_store is None:
            raise RuntimeError("Repository notifications require repository authorization")
        repository = await self.repository_store.get_by_owner_and_name(owner, name)
        await self.store.archive_repository(user, repository.id)

    async def preferences(self, user: User) -> NotificationPreferencesPublic:
        """Return the account's delivery preference and SMTP availability."""
        return NotificationPreferencesPublic(
            email=await self.store.email_enabled(user.id), email_available=settings.emails_enabled
        )

    async def set_preferences(self, user: User, *, email: bool) -> NotificationPreferencesPublic:
        """Save the recipient's delivery choice."""
        await self.store.set_email(user.id, email)
        return await self.preferences(user)

    async def repository_preferences(self, user: User, owner: str, name: str) -> RepositoryNotificationPreferences:
        """Read category settings after checking repository visibility."""
        if self.repository_store is None or self.authorization is None:
            raise RuntimeError("Repository notifications require repository authorization")
        repository = await self.repository_store.get_by_owner_and_name(owner, name)
        if not await self.authorization.can(repository, user):
            raise RepositoryNotFoundError
        return RepositoryNotificationPreferences.model_validate(
            {"categories": await self.store.categories(user.id, repository.id)}
        )

    async def set_repository_preferences(
        self, user: User, owner: str, name: str, body: RepositoryNotificationPreferences
    ) -> RepositoryNotificationPreferences:
        """Persist repository settings for this recipient only."""
        await self.repository_preferences(user, owner, name)
        if self.repository_store is None:
            raise RuntimeError("Repository notifications require repository authorization")
        repository = await self.repository_store.get_by_owner_and_name(owner, name)
        await self.store.set_categories(user.id, repository.id, list(body.categories))
        return body
