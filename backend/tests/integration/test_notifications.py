"""Verify notification delivery batching against PostgreSQL."""

import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.clients.database import create_session_factory
from app.clients.notifications import SQLNotificationStore, notification_thread
from app.clients.users import SQLUserStore
from app.entities.activity import Activity, ActivityKind, ActivityTargetType
from app.entities.notifications import (
    Notification,
    NotificationPreference,
    NotificationRepositoryPreference,
    NotificationSubscription,
)
from app.entities.repositories import Repository
from app.entities.users import User
from app.schemas.notifications import NotificationFilter

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def setup_audience(db: AsyncSession, size: int) -> tuple[list[User], Activity]:
    owner = await SQLUserStore(db).get_by_name("admin")
    assert owner is not None
    suffix = uuid.uuid4().hex
    users = [
        User(
            name=f"notify-{suffix}-{index}",
            lower_name=f"notify-{suffix}-{index}",
            email=f"notify-{suffix}-{index}@example.com",
            hashed_password="unused",
        )
        for index in range(size)
    ]
    repository = Repository(name=f"batch-{suffix}", owner_id=owner.id)
    db.add_all([repository, *users])
    await db.commit()
    activity = Activity(actor_id=owner.id, repo_id=repository.id, kind=ActivityKind.ISSUE_OPEN)
    db.add(activity)
    await db.commit()
    return users, activity


@pytest.mark.parametrize("size", [2, 25])
async def test_preferences_and_notifications_are_batched(infrastructure: dict[str, str], size: int) -> None:
    engine = create_async_engine(infrastructure["DATABASE_URL"])
    try:
        async with create_session_factory(engine)() as db:
            users, activity = await setup_audience(db, size)
            db.add_all(
                [
                    NotificationPreference(user_id=users[0].id, email=True),
                    NotificationRepositoryPreference(
                        user_id=users[0].id, repo_id=activity.repo_id, categories=["issue"]
                    ),
                    NotificationSubscription(
                        user_id=users[1].id, repo_id=activity.repo_id, thread=notification_thread(activity), muted=True
                    ),
                ]
            )
            await db.commit()
            statements = []
            commits = []

            def record_statement(
                _connection: object,
                _cursor: object,
                statement: str,
                _parameters: object,
                _context: object,
                _executemany: bool,
            ) -> None:
                statements.append(statement)

            event.listen(engine.sync_engine, "before_cursor_execute", record_statement)
            event.listen(db.sync_session, "after_commit", lambda _session: commits.append(True))
            store = SQLNotificationStore(db)
            preferences = await store.delivery_preferences([user.id for user in users], activity)
            assert len(statements) == 3
            assert preferences[users[0].id].email is True
            assert preferences[users[0].id].categories == ["issue"]
            assert preferences[users[1].id].muted is True
            assert preferences[users[1].id].email is False
            entries = [
                Notification(user_id=user.id, activity_id=activity.id, category="issue", reason="subscribed")
                for user in users
            ]
            await store.add_many(entries)
            assert len(statements) == 4  # Three preference reads and one batched INSERT, independent of audience size.
            assert len(commits) == 1
            assert len({entry.id for entry in entries}) == size
            assert all(entry.created_at is not None for entry in entries)
            assert (
                await db.scalar(
                    select(func.count()).select_from(Notification).where(Notification.activity_id == activity.id)
                )
                == size
            )
    finally:
        await engine.dispose()


async def test_personal_activity_notifications_share_the_inbox(infrastructure: dict[str, str]) -> None:
    engine = create_async_engine(infrastructure["DATABASE_URL"])
    try:
        async with create_session_factory(engine)() as db:
            owner = await SQLUserStore(db).get_by_name("admin")
            assert owner is not None
            conversation_id = uuid.uuid4()
            activity = Activity(
                actor_id=owner.id,
                repo_id=None,
                kind=ActivityKind.AGENT_RUN_COMPLETED,
                title="Find the failing test",
                target_type=ActivityTargetType.AGENT_CONVERSATION,
                target_id=conversation_id,
            )
            db.add(activity)
            await db.commit()
            notification = Notification(user_id=owner.id, activity_id=activity.id, category="agent", reason="agent")
            await SQLNotificationStore(db).add_many([notification])

            page = await SQLNotificationStore(db).page(owner, NotificationFilter())
            assert page.count == 1
            assert page.repository_counts == {"Agents": 1}
            assert page.entries[0].category == "agent"
            assert page.entries[0].activity.repo_id is None
            assert page.entries[0].activity.target_id == conversation_id
    finally:
        await engine.dispose()


async def test_notification_batch_rolls_back_together(infrastructure: dict[str, str]) -> None:
    engine = create_async_engine(infrastructure["DATABASE_URL"])
    try:
        async with create_session_factory(engine)() as db:
            users, activity = await setup_audience(db, 2)
            entries = [
                Notification(user_id=user.id, activity_id=activity.id, category="issue", reason="subscribed")
                for user in [*users, users[0]]
            ]
            with pytest.raises(IntegrityError):
                await SQLNotificationStore(db).add_many(entries)
            await db.rollback()
            assert await db.scalar(select(func.count()).select_from(Notification)) == 0
    finally:
        await engine.dispose()
