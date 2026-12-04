"""PostgreSQL-backed PydanticAI conversations stored on agent conversations."""

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, cast, override

from pydantic import TypeAdapter
from pydantic_ai.conversation_store import (
    ConversationConflict,
    ConversationEntry,
    ConversationRecord,
    ConversationStore,
)
from pydantic_ai.messages import ModelMessagesTypeAdapter
from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError

from app.entities.agents import AgentConversation, AgentConversationMessage

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

_RECORD = TypeAdapter(ConversationRecord)


def conversation_uuid(conversation_id: str) -> uuid.UUID:
    """Resolve a PydanticAI string identifier to the database's UUID key."""
    try:
        return uuid.UUID(conversation_id)
    except ValueError as error:
        raise LookupError(conversation_id) from error


class PostgresConversationStore(ConversationStore):
    """Store conversation heads on conversations and immutable messages separately.

    The conversation row owns the UI metadata and revisioned record. Messages
    commit atomically with that record. Deleting a record clears the head but
    leaves messages in place because another conversation may share them through
    a fork or branch.
    """

    def __init__(self, db: AsyncSession) -> None:
        """Use the request or durable invocation's database session."""
        self.db = db

    @override
    async def read_record(self, conversation_id: str) -> ConversationRecord | None:
        """Read the current revision-checked record."""
        try:
            key = conversation_uuid(conversation_id)
        except LookupError:
            return None
        entity = await self.db.scalar(
            select(AgentConversation).where(AgentConversation.id == key).execution_options(populate_existing=True)
        )
        if entity is None or entity.record is None:
            return None
        return _RECORD.validate_python(entity.record)

    @override
    async def read_records(self, *, scope: str | None = None, limit: int | None = None) -> Sequence[ConversationRecord]:
        """List records by last save, optionally scoped to an owner."""
        statement = (
            select(AgentConversation)
            .where(AgentConversation.revision.is_not(None))
            .order_by(AgentConversation.updated_at.desc())
        )
        if scope is not None:
            try:
                statement = statement.where(AgentConversation.user_id == uuid.UUID(scope))
            except ValueError:
                return []
        if limit is not None:
            statement = statement.limit(limit)
        entities = await self.db.scalars(statement.execution_options(populate_existing=True))
        return [_RECORD.validate_python(entity.record) for entity in entities if entity.record is not None]

    @override
    async def write_record(
        self,
        record: ConversationRecord,
        *,
        new_entries: Sequence[ConversationEntry] = (),
        expected_revision: str | None,
    ) -> None:
        """Commit a record and its new messages under an optimistic revision guard."""
        try:
            key = conversation_uuid(record.conversation_id)
            head_id = conversation_uuid(record.head_id) if record.head_id is not None else None
        except LookupError as error:
            raise ConversationConflict(record.conversation_id) from error
        new_ids = {conversation_uuid(entry.id) for entry in new_entries}
        if head_id is not None and head_id not in new_ids:
            stored = await self.db.scalar(
                select(AgentConversationMessage.id).where(AgentConversationMessage.id == head_id)
            )
            if stored is None:
                await self.db.rollback()
                raise ConversationConflict(record.conversation_id)
        values = {
            "head_id": head_id,
            "revision": record.revision,
            "record": _RECORD.dump_python(record, mode="json"),
            "updated_at": datetime.now(UTC),
        }
        messages = [
            AgentConversationMessage(
                id=conversation_uuid(entry.id),
                conversation_id=key,
                parent_id=conversation_uuid(entry.parent_id) if entry.parent_id is not None else None,
                kind=entry.kind,
                message=ModelMessagesTypeAdapter.dump_python([entry.message], mode="json")[0],
            )
            for entry in new_entries
        ]
        try:
            condition = (
                AgentConversation.revision.is_(None)
                if expected_revision is None
                else AgentConversation.revision == expected_revision
            )
            result = cast(
                CursorResult,
                await self.db.execute(
                    update(AgentConversation).where(AgentConversation.id == key, condition).values(**values)
                ),
            )
            if result.rowcount != 1:
                await self.db.rollback()
                raise ConversationConflict(record.conversation_id)
            self.db.add_all(messages)
            await self.db.commit()
        except IntegrityError as error:
            await self.db.rollback()
            raise ConversationConflict(record.conversation_id) from error

    @override
    async def delete_record(self, conversation_id: str, *, expected_revision: str) -> None:
        """Clear only the conversation record whose revision still matches."""
        try:
            key = conversation_uuid(conversation_id)
        except LookupError as error:
            raise ConversationConflict(conversation_id) from error
        result = cast(
            CursorResult,
            await self.db.execute(
                update(AgentConversation)
                .where(AgentConversation.id == key, AgentConversation.revision == expected_revision)
                .values(head_id=None, revision=None, record=None)
            ),
        )
        if result.rowcount != 1:
            await self.db.rollback()
            raise ConversationConflict(conversation_id)
        await self.db.commit()

    @override
    async def read_entry(self, entry_id: str) -> ConversationEntry:
        """Read one immutable message entry."""
        try:
            key = conversation_uuid(entry_id)
        except LookupError as error:
            raise LookupError(entry_id) from error
        entity = await self.db.scalar(
            select(AgentConversationMessage)
            .where(AgentConversationMessage.id == key)
            .execution_options(populate_existing=True)
        )
        if entity is None:
            raise LookupError(entry_id)
        return ConversationEntry(
            id=str(entity.id),
            parent_id=str(entity.parent_id) if entity.parent_id is not None else None,
            message=ModelMessagesTypeAdapter.validate_python([entity.message])[0],
            kind=cast(Literal["message"], entity.kind),
        )
