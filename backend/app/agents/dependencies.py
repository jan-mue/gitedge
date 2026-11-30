"""Restate injection, call-scoped dependency chains, and explicit agent resources."""

import inspect
from collections.abc import AsyncGenerator  # noqa: TC003 - uncalled-for evaluates provider annotations
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING, Annotated

from pydantic_ai.exceptions import UserError
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from uncalled_for import (
    CallArgument,
    Depends,
    FailedDependency,
    get_dependency_parameters,
    resolved_dependencies,
    without_dependencies,
)
from upstash_redis.asyncio import Redis as UpstashRedis

from app.agents.providers import chat_model
from app.clients.activity import ActivityStore, SQLActivityStore
from app.clients.agent_conversations import PostgresConversationStore
from app.clients.agent_streams import AgentEventStore, AgentStreamStore
from app.clients.agents import (
    AgentConversationStore,
    AgentRunStore,
    SQLAgentConversationStore,
    SQLAgentRunStore,
)
from app.clients.database import create_db_engine, create_session_factory
from app.clients.email import SMTPClient
from app.clients.notifications import SQLNotificationStore
from app.clients.users import SQLUserStore, UserStore
from app.config import settings
from app.schemas.agent_turns import AgentTurnRequest
from app.services.notifications import NotificationService

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic_ai.models import Model


def inject[**P, R](function: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Resolve dependencies while retaining Restate's typed, positional handler interface.

    Dependencies are hidden from discovery, but explicit keyword values override
    them in tests. Uncalled-for owns call-scoped caching and async cleanup.
    """
    injected = without_dependencies(function)
    original = inspect.signature(function, eval_str=True)
    public = inspect.signature(injected)
    public = public.replace(
        parameters=[original.parameters.get(parameter.name, parameter) for parameter in public.parameters.values()],
        return_annotation=original.return_annotation,
    )
    dependencies = get_dependency_parameters(function)

    @wraps(function)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        overrides = {name: kwargs.pop(name) for name in dependencies if name in kwargs}
        arguments = public.bind(*args, **kwargs)
        return await injected(**arguments.arguments, **overrides)

    wrapper.__signature__ = public  # ty: ignore[missing-attribute] - standard Python callable signature metadata
    return wrapper


@dataclass(kw_only=True)
class AgentDeps:
    """Resources available to a sandbox-free chat agent."""

    streams: AgentEventStore


SessionFactoryDep = Annotated[
    async_sessionmaker[AsyncSession], Depends(create_session_factory, engine=Depends(create_db_engine))
]


@asynccontextmanager
async def get_session(factory: SessionFactoryDep) -> AsyncGenerator[AsyncSession]:
    """Keep one session and its engine on the current handler's event loop."""
    async with factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_agent_conversation_store(session: SessionDep) -> AgentConversationStore:
    """Keep conversation store construction inside the dependency graph."""
    return SQLAgentConversationStore(session)


AgentConversationStoreDep = Annotated[AgentConversationStore, Depends(get_agent_conversation_store)]


def get_agent_run_store(session: SessionDep) -> AgentRunStore:
    """Keep durable run store construction inside the dependency graph."""
    return SQLAgentRunStore(session)


AgentRunStoreDep = Annotated[AgentRunStore, Depends(get_agent_run_store)]


def get_conversation_store(session: SessionDep) -> PostgresConversationStore:
    """Build the message store on the invocation-scoped database session."""
    return PostgresConversationStore(session)


ConversationStoreDep = Annotated[PostgresConversationStore, Depends(get_conversation_store)]
UserStoreDep = Annotated[UserStore, Depends(SQLUserStore, db=Depends(get_session))]


def get_activity_store(session: SessionDep) -> ActivityStore:
    """Record terminal agent runs in the shared activity feed."""
    return SQLActivityStore(session)


ActivityStoreDep = Annotated[ActivityStore, Depends(get_activity_store)]


def get_agent_notification_service(session: SessionDep) -> NotificationService:
    """Use the shared inbox for personal agent activity without repository dependencies."""
    return NotificationService(
        SQLNotificationStore(session),
        repository_store=None,
        email_client=SMTPClient(),
        background_tasks=None,
        authorization=None,
    )


AgentNotificationServiceDep = Annotated[NotificationService, Depends(get_agent_notification_service)]


@asynccontextmanager
async def get_tcp_redis() -> AsyncGenerator[Redis | None]:
    """Own the native socket pool for this call, never a process-wide event loop."""
    if settings.REDIS_KIND == "rest":
        yield None
    else:
        async with Redis.from_url(
            settings.REDIS_URL, password=settings.REDIS_PASSWORD, decode_responses=False
        ) as client:
            yield client


@asynccontextmanager
async def get_http_redis() -> AsyncGenerator[UpstashRedis | None]:
    """Close the serverless Redis transport on the same loop that created it."""
    if settings.REDIS_KIND != "rest":
        yield None
        return
    client = UpstashRedis(url=settings.REDIS_URL, token=settings.REDIS_PASSWORD or "")
    try:
        yield client
    finally:
        await client.close()


TCPRedisDep = Annotated[Redis | None, Depends(get_tcp_redis)]
HTTPRedisDep = Annotated[UpstashRedis | None, Depends(get_http_redis)]


def get_streams(tcp: TCPRedisDep, http: HTTPRedisDep) -> AgentStreamStore:
    """Share the call's transport between durable output and cancellation."""
    if http is not None:
        return AgentStreamStore(http)
    if tcp is None:
        raise ValueError("No Redis transport is configured")
    return AgentStreamStore(tcp)


StreamsDep = Annotated[AgentStreamStore, Depends(get_streams)]


@dataclass(kw_only=True)
class AgentRunResources:
    """Database authorization and conversation resources for one durable run."""

    conversations: AgentConversationStore
    runs: AgentRunStore
    conversation_store: PostgresConversationStore
    activities: ActivityStore
    notifications: NotificationService
    users: UserStore
    streams: AgentEventStore


def get_run_resources(
    conversations: AgentConversationStoreDep,
    runs: AgentRunStoreDep,
    conversation_store: ConversationStoreDep,
    activities: ActivityStoreDep,
    notifications: AgentNotificationServiceDep,
    users: UserStoreDep,
    streams: StreamsDep,
) -> AgentRunResources:
    """Cache stores once within this run's dependency chain."""
    return AgentRunResources(
        conversations=conversations,
        runs=runs,
        conversation_store=conversation_store,
        activities=activities,
        notifications=notifications,
        users=users,
        streams=streams,
    )


AgentRunResourcesDep = Annotated[AgentRunResources, Depends(get_run_resources)]


def get_agent_deps(streams: StreamsDep) -> AgentDeps:
    """Resolve the resources available to the chat agent."""
    return AgentDeps(streams=streams)


TurnRequestDep = Annotated[AgentTurnRequest, CallArgument("request")]


@asynccontextmanager
async def get_run_deps(request: TurnRequestDep) -> AsyncGenerator[AgentDeps]:
    """Resolve the chat dependency chain for the full handler lifetime."""
    async with resolved_dependencies(get_agent_deps, {"request": request}) as arguments:
        for value in arguments.values():
            if isinstance(value, FailedDependency):
                raise value.error
        yield get_agent_deps(**arguments)


@asynccontextmanager
async def get_chat_model(request: TurnRequestDep) -> AsyncGenerator[Model]:
    """Resolve the configured Ollama model outside the durable journal."""
    provider, _, _model = request.model.partition(":")
    if provider != "ollama":
        raise UserError("Only Ollama models are supported")
    async with chat_model(request.model) as model:
        yield model
