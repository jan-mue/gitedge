"""PostgreSQL-backed PydanticAI conversations stored on agent conversations."""

import uuid
from typing import TYPE_CHECKING, Literal, cast, override

from pydantic import TypeAdapter
from pydantic_ai.conversation_store import (
    ConversationConflict,
    ConversationEntry,
    ConversationRecord,
    ConversationStore,
)
from pydantic_ai.messages import ModelMessagesTypeAdapter

from app.entities.agents import AgentConversationMessage

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.clients.agents import SQLAgentConversationStore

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

    def __init__(self, conversations: SQLAgentConversationStore) -> None:
        """Use the conversation store from the request or durable invocation."""
        self.conversations = conversations

    @override
    async def read_record(self, conversation_id: str) -> ConversationRecord | None:
        """Read the current revision-checked record."""
        try:
            key = conversation_uuid(conversation_id)
        except LookupError:
            return None
        entity = await self.conversations.find(key)
        if entity is None or entity.record is None:
            return None
        return _RECORD.validate_python(entity.record)

    @override
    async def read_records(self, *, scope: str | None = None, limit: int | None = None) -> Sequence[ConversationRecord]:
        """List records by last save, optionally scoped to an owner."""
        entities = await self.conversations.find_records(scope=scope, limit=limit)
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
        if head_id is not None and head_id not in new_ids and await self.conversations.find_message(head_id) is None:
            raise ConversationConflict(record.conversation_id)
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
        if not await self.conversations.write_record(
            key,
            head_id=head_id,
            revision=record.revision,
            record=_RECORD.dump_python(record, mode="json"),
            expected_revision=expected_revision,
            messages=messages,
        ):
            raise ConversationConflict(record.conversation_id)

    @override
    async def delete_record(self, conversation_id: str, *, expected_revision: str) -> None:
        """Clear only the conversation record whose revision still matches."""
        try:
            key = conversation_uuid(conversation_id)
        except LookupError as error:
            raise ConversationConflict(conversation_id) from error
        if not await self.conversations.clear_record(key, expected_revision=expected_revision):
            raise ConversationConflict(conversation_id)

    @override
    async def read_entry(self, entry_id: str) -> ConversationEntry:
        """Read one immutable message entry."""
        try:
            key = conversation_uuid(entry_id)
        except LookupError as error:
            raise LookupError(entry_id) from error
        entity = await self.conversations.find_message(key)
        if entity is None:
            raise LookupError(entry_id)
        return self._entry(entity)

    @override
    async def read_history(self, head_id: str | None, *, limit: int | None = None) -> list[ConversationEntry]:
        """Read the selected branch in one query, including any shared fork ancestors."""
        if limit is not None and limit < 0:
            raise ValueError("limit must not be negative")
        if head_id is None:
            return []
        key = conversation_uuid(head_id)
        if limit == 0:
            return []
        messages = await self.conversations.find_message_history(key, limit=limit)
        if not messages:
            raise LookupError(head_id)
        if (limit is None or len(messages) < limit) and messages[0].parent_id is not None:
            raise LookupError(str(messages[0].parent_id))
        return [self._entry(message) for message in messages]

    @staticmethod
    def _entry(entity: AgentConversationMessage) -> ConversationEntry:
        return ConversationEntry(
            id=str(entity.id),
            parent_id=str(entity.parent_id) if entity.parent_id is not None else None,
            message=ModelMessagesTypeAdapter.validate_python([entity.message])[0],
            kind=cast(Literal["message"], entity.kind),
        )
