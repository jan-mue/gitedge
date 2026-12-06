from typing import TYPE_CHECKING

from sqlalchemy import select

from app.clients.agent_credentials import SQLAgentCredentialStore
from app.entities.users import User

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def test_agent_credentials_round_trip_and_preserve_omitted_values(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        user = await db.scalar(select(User).where(User.email == "admin@example.com"))
        assert user is not None
        store = SQLAgentCredentialStore(db)
        await store.remove(user.id, "opencode-zen")

        saved = await store.save(user.id, "opencode-zen", "Zen", "first-secret")
        assert saved.label == "Zen"
        assert saved.base_url is None
        assert store.decrypt(saved) == "first-secret"

        rotated = await store.save(user.id, "opencode-zen", "Renamed", "new-secret")
        assert rotated.label == "Renamed"
        assert store.decrypt(rotated) == "new-secret"

        preserved = await store.save(user.id, "opencode-zen", "Renamed again", None)
        assert store.decrypt(preserved) == "new-secret"

        await store.remove(user.id, "opencode-zen")
        assert await store.list_for_user(user.id) == []
