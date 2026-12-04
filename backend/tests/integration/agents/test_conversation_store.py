import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.conversation import Conversation
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlalchemy import select

from app.clients.agent_conversations import PostgresConversationStore
from app.clients.agents import SQLAgentConversationStore
from app.entities.agents import AgentConversation
from app.entities.users import User

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def test_postgres_conversation_store_round_trips_and_guards_revisions(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        user = await db.scalar(select(User).where(User.email == "admin@example.com"))
        assert user is not None
        store = PostgresConversationStore(SQLAgentConversationStore(db))
        conversation_id = str(uuid.uuid4())
        scope = str(user.id)
        conversation_row = AgentConversation(id=uuid.UUID(conversation_id), user_id=user.id, title="Conversation store")
        db.add(conversation_row)
        await db.commit()
        conversation = Conversation(conversation_id=conversation_id)
        conversation.messages.append(ModelRequest(parts=[UserPromptPart(content="hello")]))
        await store.save(conversation, scope=scope)

        loaded = await store.load(conversation_id, scope=scope)
        assert loaded is not None
        assert loaded.messages == conversation.messages
        assert loaded.usage == conversation.usage

        stale = await store.load(conversation_id, scope=scope)
        assert stale is not None
        loaded.messages.append(ModelResponse(parts=[TextPart(content="hi")]))
        await store.save(loaded, scope=scope)
        stale.messages.append(ModelResponse(parts=[TextPart(content="other")]))
        with pytest.raises(ConversationConflict):
            await store.save(stale, scope=scope)

        assert await store.load(conversation_id, scope=str(uuid.uuid4())) is None
        records = await store.list_conversations(scope=scope)
        assert [record.conversation_id for record in records] == [conversation_id]

        latest = await store.load(conversation_id, scope=scope)
        assert latest is not None
        await store.delete(conversation_id, scope=scope)
        assert await store.load(conversation_id, scope=scope) is None
        await db.delete(conversation_row)
        await db.commit()
