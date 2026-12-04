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
        await store.remove(user.id, "ollama")

        saved = await store.save(user.id, "ollama", "Local", None, "http://localhost:11434/v1")
        assert saved.label == "Local"
        assert saved.base_url == "http://localhost:11434/v1"
        assert store.decrypt(saved) is None

        rotated = await store.save(user.id, "ollama", "Renamed", "new-secret", None)
        assert rotated.label == "Renamed"
        assert rotated.base_url == "http://localhost:11434/v1"
        assert store.decrypt(rotated) == "new-secret"

        preserved = await store.save(user.id, "ollama", "Renamed again", None, None)
        assert store.decrypt(preserved) == "new-secret"

        await store.remove(user.id, "ollama")
        assert await store.list_for_user(user.id) == []
