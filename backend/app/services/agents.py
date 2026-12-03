"""Agent chat orchestration with durable run submission."""

import uuid
from typing import TYPE_CHECKING

from app.agents.providers import available_models
from app.clients.agent_invocations import AgentInvocationClient, RestateInvocationClient
from app.entities.agents import AgentConversation, AgentRun
from app.exceptions import ConflictError, InvalidInputError, NotFoundError
from app.schemas.agents import ConversationPublic

if TYPE_CHECKING:
    from pydantic_ai.conversation_store import ConversationStore
    from pydantic_ai.messages import ModelMessage

    from app.clients.agents import AgentConversationStore, AgentRunStore
    from app.entities.users import User
    from app.schemas.agents import ConversationCreate, ConversationUpdate, RunCreate


class AgentService:
    """Authorize private chats and keep every model call behind Restate."""

    def __init__(
        self,
        conversations: AgentConversationStore,
        runs: AgentRunStore,
        conversation_store: ConversationStore,
        invocations: AgentInvocationClient | None = None,
    ) -> None:
        """Inject storage and the durable submission boundary."""
        self.invocations = invocations or RestateInvocationClient()
        self.conversations = conversations
        self.runs = runs
        self.conversation_store = conversation_store

    async def conversation(self, conversation_id: uuid.UUID, user: User) -> AgentConversation:
        """Authorize history, submissions, and event replay identically."""
        conversation = await self.conversations.find(conversation_id)
        if conversation is None or conversation.user_id != user.id:
            raise NotFoundError("Conversation not found")
        return conversation

    async def create_conversation(self, body: ConversationCreate, user: User) -> AgentConversation:
        """Create an empty private conversation owned by the authenticated user."""
        conversation = AgentConversation(id=uuid.uuid4(), user_id=user.id, title=body.title)
        await self.conversations.add(conversation)
        return conversation

    async def submit(self, conversation_id: uuid.UUID, body: RunCreate, user: User) -> AgentRun:
        """Durably enqueue a run; request IDs are scoped to the authorized conversation."""
        conversation = await self.conversation(conversation_id, user)
        if conversation.archived:
            raise ConflictError("This conversation is archived")
        if body.model not in await available_models():
            raise InvalidInputError("Model is not configured")
        agent_run = await self.runs.request(conversation.id, str(body.request_id))
        if agent_run is None:
            agent_run = AgentRun(
                id=uuid.uuid5(conversation.id, str(body.request_id)),
                conversation_id=conversation.id,
                request_id=str(body.request_id),
                model=body.model,
                reasoning_effort=body.reasoning_effort,
                prompt=body.prompt,
                status="pending",
            )
            agent_run = await self.runs.create_run(agent_run)
        if (
            agent_run.prompt != body.prompt
            or agent_run.model != body.model
            or agent_run.reasoning_effort != body.reasoning_effort
        ):
            raise ConflictError("Request ID already used for a different run")
        if agent_run.invocation_id:
            return agent_run
        try:
            agent_run.invocation_id = await self.invocations.submit(agent_run.id)
        except Exception as error:
            await self.runs.fail(agent_run, type(error).__name__)
            raise
        await self.runs.update(agent_run)
        return agent_run

    async def cancel_pending_run(self, agent_run: AgentRun) -> AgentRun:
        """Terminate a run that has no active handler yet so it cannot stay queued forever."""
        if agent_run.status == "pending":
            await self.runs.fail(agent_run, "RunCancelled")
        return agent_run

    async def list_conversations(self, user: User) -> list[ConversationPublic]:
        """Include the active durable run so a page refresh can reconnect."""
        result = []
        for item in await self.conversations.conversations(user.id):
            view = ConversationPublic.model_validate(item)
            active = await self.runs.active_run(item.id)
            view.active_run = active.id if active else None
            result.append(view)
        return result

    async def update_conversation(
        self, conversation_id: uuid.UUID, body: ConversationUpdate, user: User
    ) -> ConversationPublic:
        """Rename, pin, or archive an owned conversation."""
        conversation = await self.conversation(conversation_id, user)
        if body.archived and await self.runs.active_run(conversation_id):
            raise ConflictError("Wait for the active run before archiving this conversation")
        await self.conversations.update(conversation, body.model_dump(exclude_none=True))
        return ConversationPublic.model_validate(conversation)

    async def get_run(self, run_id: uuid.UUID, user: User) -> AgentRun:
        """Authorize status, terminal output, and notification mutations uniformly."""
        agent_run = await self.runs.find(run_id)
        if agent_run is None:
            raise NotFoundError("Run not found")
        await self.conversation(agent_run.conversation_id, user)
        return agent_run

    async def messages(self, conversation_id: uuid.UUID, user: User) -> list[ModelMessage]:
        """Read the authorized conversation's persisted PydanticAI messages."""
        conversation = await self.conversation(conversation_id, user)
        stored = await self.conversation_store.load(str(conversation.id), scope=str(user.id))
        return stored.messages if stored is not None else []

    async def delete_conversation(self, conversation_id: uuid.UUID, user: User) -> None:
        """Delete an idle owned conversation and its persisted messages."""
        conversation = await self.conversation(conversation_id, user)
        if await self.runs.active_run(conversation.id):
            raise ConflictError("Wait for the active run before deleting this conversation")
        await self.conversation_store.delete(str(conversation.id), scope=str(user.id))
        await self.conversations.delete(conversation)
