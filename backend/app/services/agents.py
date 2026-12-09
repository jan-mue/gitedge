"""Agent conversation orchestration with durable run submission."""

import uuid
from typing import TYPE_CHECKING

from app.agents.catalog import agent_providers
from app.agents.providers import available_models
from app.clients.agent_invocations import AgentInvocationClient, RestateInvocationClient
from app.clients.cache import NoopCacheClient
from app.config import settings
from app.entities.agents import AgentConversation, AgentEnvironment, AgentRun
from app.exceptions import ConflictError, InvalidInputError, NotFoundError
from app.schemas.agents import ConversationPublic, CredentialPublic, EnvironmentPublic

if TYPE_CHECKING:
    from pydantic_ai.conversation_store import ConversationStore
    from pydantic_ai.messages import ModelMessage

    from app.clients.agent_credentials import AgentCredentialStore
    from app.clients.agent_repositories import AgentRepositoryClient
    from app.clients.agents import AgentConversationStore, AgentEnvironmentStore, AgentRunStore
    from app.clients.cache import AbstractCacheClient
    from app.clients.repositories import RepositoryStore
    from app.entities.users import User
    from app.schemas.agents import (
        ConversationCreate,
        ConversationUpdate,
        CredentialCreate,
        EnvironmentCreate,
        EnvironmentUpdate,
        RunCreate,
    )
    from app.services.authorization import AuthorizationService


class AgentService:
    """Authorize private conversations and keep every model call behind Restate."""

    def __init__(
        self,
        conversations: AgentConversationStore,
        runs: AgentRunStore,
        conversation_store: ConversationStore,
        credentials: AgentCredentialStore,
        invocations: AgentInvocationClient | None = None,
        cache: AbstractCacheClient | None = None,
        *,
        workspaces: AgentEnvironmentStore | None = None,
        repositories: RepositoryStore | None = None,
        authorization: AuthorizationService | None = None,
        sources: AgentRepositoryClient | None = None,
    ) -> None:
        """Inject storage, credentials, durable submissions, and workspace collaborators."""
        self.invocations = invocations or RestateInvocationClient()
        self.conversations = conversations
        self.runs = runs
        self.conversation_store = conversation_store
        self.credentials = credentials
        self.cache = cache or NoopCacheClient()
        self.workspaces = workspaces
        self.repositories = repositories
        self.authorization = authorization
        self.sources = sources

    async def conversation(self, conversation_id: uuid.UUID, user: User) -> AgentConversation:
        """Authorize history, submissions, and event replay identically."""
        conversation = await self.conversations.find(conversation_id)
        if conversation is None or conversation.user_id != user.id:
            raise NotFoundError("Conversation not found")
        return conversation

    async def environment(self, environment_id: uuid.UUID, user: User) -> AgentEnvironment:
        """Hide another user's environment and recheck every repository permission."""
        if self.workspaces is None or self.repositories is None or self.authorization is None:
            raise RuntimeError("Workspace storage is not configured")
        environment = await self.workspaces.find(environment_id)
        if environment is None or environment.user_id != user.id:
            raise NotFoundError("Environment not found")
        for repository_id in await self.workspaces.repositories(environment.id):
            await self.authorization.require(await self.repositories.get(repository_id), user)
        return environment

    async def create_environment(self, body: EnvironmentCreate, user: User) -> AgentEnvironment:
        """Create a private repository collection after checking every member."""
        if self.workspaces is None or self.repositories is None or self.authorization is None or self.sources is None:
            raise RuntimeError("Workspace storage is not configured")
        repository_ids: list[uuid.UUID] = []
        for name in body.repositories:
            owner, separator, repository_name = name.partition("/")
            if not separator or not owner or not repository_name or "/" in repository_name:
                raise InvalidInputError("Repositories must use owner/name")
            repository = await self.repositories.get_by_owner_and_name(owner, repository_name)
            await self.authorization.require(repository, user)
            repository_ids.append(repository.id)
        environment = AgentEnvironment(
            id=uuid.uuid4(),
            user_id=user.id,
            name=body.name,
            setup_script=body.setup_script,
            instructions=body.instructions,
        )
        await self.sources.export(environment.id, repository_ids)
        await self.workspaces.create_environment(environment, list(dict.fromkeys(repository_ids)))
        return environment

    async def list_environments(self, user: User) -> list[EnvironmentPublic]:
        """Return collections with their repository names, never internal storage keys."""
        if self.workspaces is None:
            raise RuntimeError("Workspace storage is not configured")
        result = []
        for item in await self.workspaces.environments(user.id):
            view = EnvironmentPublic.model_validate(item)
            view.repositories = await self.workspaces.repository_names(item.id)
            result.append(view)
        return result

    async def update_environment(
        self, environment_id: uuid.UUID, body: EnvironmentUpdate, user: User
    ) -> EnvironmentPublic:
        """Save setup configuration for future images without altering running forks."""
        if self.workspaces is None:
            raise RuntimeError("Workspace storage is not configured")
        environment = await self.environment(environment_id, user)
        await self.workspaces.update(environment, body.model_dump())
        return EnvironmentPublic.model_validate(environment)

    async def models(self, user: User) -> list[str]:
        """List models available through the account's configured connections."""
        return await available_models(user.id, self.credentials, self.cache)

    async def provider_connections(self, user: User) -> list[CredentialPublic]:
        """List stored connections plus deployment-managed providers."""
        specs = agent_providers()
        stored = [
            CredentialPublic.model_validate(connection)
            for connection in await self.credentials.list_for_user(user.id)
            if specs.get(connection.provider) is not None and specs[connection.provider].editable
        ]
        managed = [
            CredentialPublic(
                provider=provider, label=spec.label, base_url=settings.AGENTS_OLLAMA_BASE_URL, editable=False
            )
            for provider, spec in specs.items()
            if not spec.editable
        ]
        return [*managed, *stored]

    async def save_connection(self, provider: str, body: CredentialCreate, user: User) -> CredentialPublic:
        """Replace an account-owned provider connection."""
        spec = agent_providers().get(provider)
        if spec is None:
            raise InvalidInputError("Unknown agent provider")
        if not spec.editable:
            raise InvalidInputError("This provider is managed by the deployment")
        connection = await self.credentials.save(
            user.id,
            provider,
            body.label,
            body.secret.get_secret_value() if body.secret else None,
        )
        return CredentialPublic.model_validate(connection)

    async def remove_connection(self, provider: str, user: User) -> None:
        """Revoke one account-owned provider connection."""
        spec = agent_providers().get(provider)
        if spec is None:
            raise InvalidInputError("Unknown agent provider")
        if not spec.editable:
            raise InvalidInputError("This provider is managed by the deployment")
        await self.credentials.remove(user.id, provider)

    async def create_conversation(self, body: ConversationCreate, user: User) -> AgentConversation:
        """Create a setup or coding conversation owned by the authenticated user."""
        environment = await self.environment(body.environment_id, user)
        if body.kind == "coding" and not environment.snapshot_id:
            raise ConflictError("Complete an environment setup run first")
        conversation = AgentConversation(
            id=uuid.uuid4(),
            user_id=user.id,
            title=body.title,
            kind=body.kind,
            environment_id=environment.id,
            snapshot_id=environment.snapshot_id,
        )
        await self.conversations.add(conversation)
        return conversation

    async def submit(self, conversation_id: uuid.UUID, body: RunCreate, user: User) -> AgentRun:
        """Durably enqueue a run; request IDs are scoped to the authorized conversation."""
        conversation = await self.conversation(conversation_id, user)
        if conversation.archived:
            raise ConflictError("This conversation is archived")
        provider = body.model.partition(":")[0]
        if (
            body.model not in await available_models(user.id, self.credentials, self.cache)
            and body.model not in settings.AGENTS_MODELS
            and await self.credentials.connection(user.id, provider) is None
        ):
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
            if item.kind not in {"setup", "coding"}:
                continue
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
