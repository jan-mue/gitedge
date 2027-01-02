import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.conversation import Conversation
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlalchemy import event, select

from app.clients.agent_conversations import PostgresConversationStore
from app.clients.agents import SQLAgentConversationStore
from app.entities.agents import AgentConversation, AgentConversationMessage
from app.entities.users import User

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection, ExecutionContext
    from sqlalchemy.engine.interfaces import DBAPICursor, _DBAPIAnyExecuteParams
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


async def test_postgres_conversation_history_reads_shared_messages_in_one_query(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        user = await db.scalar(select(User).where(User.email == "admin@example.com"))
        assert user is not None
        store = PostgresConversationStore(SQLAgentConversationStore(db))
        original_id, fork_id = uuid.uuid4(), uuid.uuid4()
        original_row = AgentConversation(id=original_id, user_id=user.id, title="Original")
        fork_row = AgentConversation(id=fork_id, user_id=user.id, title="Fork")
        db.add_all([original_row, fork_row])
        await db.commit()
        scope = str(user.id)
        original = Conversation(conversation_id=str(original_id))
        original.messages.extend(ModelRequest(parts=[UserPromptPart(content=f"prompt {i}")]) for i in range(40))
        entries = await store.save(original, scope=scope)
        forked = await store.fork(str(original_id), at=20, new_conversation_id=str(fork_id), scope=scope)
        forked.messages.append(ModelResponse(parts=[TextPart(content="forked response")]))
        fork_entries = await store.save(forked, scope=scope)

        statements: list[str] = []

        def record_statement(
            _connection: Connection,
            _cursor: DBAPICursor,
            statement: str,
            _parameters: _DBAPIAnyExecuteParams,
            _context: ExecutionContext | None,
            _executemany: bool,
        ) -> None:
            statements.append(statement)

        connection = await db.connection()
        event.listen(connection.sync_connection, "before_cursor_execute", record_statement)
        try:
            history = await store.load_entries(str(fork_id), scope=scope)
            assert history == [*entries[:20], *fork_entries]
            assert len(statements) == 2  # Read the revisioned record and entire ancestor chain.
            assert statements[1].startswith("WITH RECURSIVE")
        finally:
            event.remove(connection.sync_connection, "before_cursor_execute", record_statement)
        head_id = fork_entries[-1].id
        assert await store.read_history(head_id, limit=2) == [entries[19], fork_entries[0]]
        assert await store.read_history(head_id, limit=99) == history
        assert await store.read_history(head_id, limit=0) == []
        assert await store.load_entries(str(fork_id), scope=scope, limit=0) == []
        assert await store.read_history(None) == []
        for candidate in (head_id, None):
            with pytest.raises(ValueError, match="limit must not be negative"):
                await store.read_history(candidate, limit=-1)
        for limit in (None, 0, 1):
            with pytest.raises(LookupError):
                await store.read_history("invalid UUID", limit=limit)
        with pytest.raises(LookupError):
            await store.read_history(str(uuid.uuid4()))
        for limit in (-1, 0):
            with pytest.raises(ValueError, match="query limit must be positive"):
                await store.conversations.find_message_history(uuid.UUID(head_id), limit=limit)

        # A truncated window does not need its oldest entry's missing parent,
        # whereas a full read must report the missing entry rather than truncate.
        head = await db.get(AgentConversationMessage, uuid.UUID(head_id))
        assert head is not None
        missing_id = uuid.uuid4()
        head.parent_id = missing_id
        await db.flush()
        assert len(await store.read_history(head_id, limit=1)) == 1
        with pytest.raises(LookupError, match=str(missing_id)):
            await store.read_history(head_id)
        await db.rollback()
        await db.delete(fork_row)
        await db.delete(original_row)
        await db.commit()
