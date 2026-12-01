import uuid

import pytest
from pydantic_ai.conversation import Conversation
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

from app.clients.agent_conversations import PostgresConversationStore
from app.clients.database import create_db_engine, create_session_factory


async def test_postgres_conversation_store_round_trips_and_guards_revisions(
    infrastructure: dict[str, str],
) -> None:
    del infrastructure
    async with create_db_engine() as engine, create_session_factory(engine)() as db:
        store = PostgresConversationStore(db)
        conversation_id = str(uuid.uuid4())
        scope = str(uuid.uuid4())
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
