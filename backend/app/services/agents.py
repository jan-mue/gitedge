"""Agent chat orchestration with durable turn submission."""

import uuid
from typing import TYPE_CHECKING

from app.agents.providers import available_models
from app.clients.agent_invocations import AgentInvocationClient, RestateInvocationClient
from app.entities.agents import AgentRun, AgentSession
from app.exceptions import ConflictError, InvalidInputError, NotFoundError
from app.schemas.agents import SessionPublic

if TYPE_CHECKING:
    from pydantic_ai.conversation_store import ConversationStore
    from pydantic_ai.messages import ModelMessage

    from app.clients.agents import AgentStore
    from app.entities.users import User
    from app.schemas.agents import RunCreate, SessionCreate, SessionUpdate


class AgentService:
    """Authorize private chats and keep every model call behind Restate."""

    def __init__(
        self,
        store: AgentStore,
        conversations: ConversationStore,
        invocations: AgentInvocationClient | None = None,
    ) -> None:
        """Inject storage and the durable submission boundary."""
        self.invocations = invocations or RestateInvocationClient()
        self.store = store
        self.conversations = conversations

    async def session(self, session_id: uuid.UUID, user: User) -> AgentSession:
        """Authorize chat history, submissions, and event replay identically."""
        session = await self.store.find(session_id)
        if session is None or session.user_id != user.id:
            raise NotFoundError("Session not found")
        return session

    async def create_session(self, body: SessionCreate, user: User) -> AgentSession:
        """Create an empty private conversation owned by the authenticated user."""
        session = AgentSession(id=uuid.uuid4(), user_id=user.id, title=body.title)
        await self.store.add(session)
        return session

    async def submit(self, session_id: uuid.UUID, body: RunCreate, user: User) -> AgentRun:
        """Durably enqueue a turn; request IDs are scoped to the authorized chat."""
        session = await self.session(session_id, user)
        if session.archived:
            raise ConflictError("This chat is archived")
        if body.model not in await available_models():
            raise InvalidInputError("Model is not configured")
        turn = await self.store.request(session.id, str(body.request_id))
        if turn is None:
            turn = AgentRun(
                id=uuid.uuid5(session.id, str(body.request_id)),
                session_id=session.id,
                request_id=str(body.request_id),
                model=body.model,
                prompt=body.prompt,
                status="pending",
            )
            turn = await self.store.create_run(turn)
        if turn.prompt != body.prompt or turn.model != body.model:
            raise ConflictError("Request ID already used for a different turn")
        if turn.invocation_id:
            return turn
        turn.invocation_id = await self.invocations.submit(turn.id)
        await self.store.save_run(turn)
        return turn

    async def list_sessions(self, user: User) -> list[SessionPublic]:
        """Include the active durable turn so a page refresh can reconnect."""
        result = []
        for item in await self.store.sessions(user.id):
            view = SessionPublic.model_validate(item)
            active = await self.store.active_run(item.id)
            view.active_run = active.id if active else None
            result.append(view)
        return result

    async def update_session(self, session_id: uuid.UUID, body: SessionUpdate, user: User) -> SessionPublic:
        """Rename, pin, or archive an owned conversation."""
        session = await self.session(session_id, user)
        if body.archived and await self.store.active_run(session_id):
            raise ConflictError("Wait for the active run before archiving this chat")
        await self.store.update(session, body.model_dump(exclude_none=True))
        return SessionPublic.model_validate(session)

    async def get_run(self, run_id: uuid.UUID, user: User) -> AgentRun:
        """Authorize status, terminal output, and notification mutations uniformly."""
        turn = await self.store.run(run_id)
        if turn is None:
            raise NotFoundError("Run not found")
        await self.session(turn.session_id, user)
        return turn

    async def messages(self, session_id: uuid.UUID, user: User) -> list[ModelMessage]:
        """Read the authorized conversation's persisted PydanticAI messages."""
        session = await self.session(session_id, user)
        conversation = await self.conversations.load(str(session.id), scope=str(user.id))
        return conversation.messages if conversation is not None else []

    async def delete_session(self, session_id: uuid.UUID, user: User) -> None:
        """Delete an idle owned conversation and its persisted messages."""
        session = await self.session(session_id, user)
        if await self.store.active_run(session.id):
            raise ConflictError("Wait for the active run before deleting this chat")
        await self.conversations.delete(str(session.id), scope=str(user.id))
        await self.store.delete(session)
