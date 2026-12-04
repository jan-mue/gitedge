"""Restate injection, call-scoped dependency chains, and explicit agent resources."""

import inspect
from collections.abc import AsyncGenerator  # noqa: TC003 - uncalled-for evaluates provider annotations
from contextlib import asynccontextmanager
from functools import wraps
from typing import TYPE_CHECKING, Annotated

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from uncalled_for import (
    Depends,
    get_dependency_parameters,
    without_dependencies,
)
from upstash_redis.asyncio import Redis as UpstashRedis

from app.agents.chat import AgentDeps
from app.clients.activity import ActivityStore, SQLActivityStore
from app.clients.agent_conversations import PostgresConversationStore
from app.clients.agent_credentials import AgentCredentialStore, SQLAgentCredentialStore
from app.clients.agent_streams import AgentStreamStore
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
from app.services.agent_runner import AgentRunnerService
from app.services.notifications import NotificationService

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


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


SessionFactoryDep = Annotated[
    async_sessionmaker[AsyncSession], Depends(create_session_factory, engine=Depends(create_db_engine))
]


@asynccontextmanager
async def get_session(factory: SessionFactoryDep) -> AsyncGenerator[AsyncSession]:
    """Keep one session and its engine on the current handler's event loop."""
    async with factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_agent_conversation_store(session: SessionDep) -> SQLAgentConversationStore:
    """Keep conversation store construction inside the dependency graph."""
    return SQLAgentConversationStore(session)


AgentConversationStoreDep = Annotated[AgentConversationStore, Depends(get_agent_conversation_store)]
SQLAgentConversationStoreDep = Annotated[SQLAgentConversationStore, Depends(get_agent_conversation_store)]


def get_agent_run_store(session: SessionDep) -> AgentRunStore:
    """Keep durable run store construction inside the dependency graph."""
    return SQLAgentRunStore(session)


AgentRunStoreDep = Annotated[AgentRunStore, Depends(get_agent_run_store)]


def get_conversation_store(conversations: SQLAgentConversationStoreDep) -> PostgresConversationStore:
    """Build the record store on the invocation-scoped conversation store."""
    return PostgresConversationStore(conversations)


ConversationStoreDep = Annotated[PostgresConversationStore, Depends(get_conversation_store)]


def get_agent_credential_store(session: SessionDep) -> AgentCredentialStore:
    """Keep provider connection construction inside the dependency graph."""
    return SQLAgentCredentialStore(session)


AgentCredentialStoreDep = Annotated[AgentCredentialStore, Depends(get_agent_credential_store)]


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


def get_agent_runner_service(
    conversations: AgentConversationStoreDep,
    runs: AgentRunStoreDep,
    conversation_store: ConversationStoreDep,
    credentials: AgentCredentialStoreDep,
    activities: ActivityStoreDep,
    notifications: AgentNotificationServiceDep,
    users: UserStoreDep,
) -> AgentRunnerService:
    """Construct the durable run service with its call-scoped stores."""
    return AgentRunnerService(
        conversations=conversations,
        runs=runs,
        conversation_store=conversation_store,
        credentials=credentials,
        activities=activities,
        notifications=notifications,
        users=users,
    )


def get_agent_deps(streams: StreamsDep) -> AgentDeps:
    """Resolve the resources available to the chat agent."""
    return AgentDeps(streams=streams)


AgentRunnerServiceDep = Annotated[AgentRunnerService, Depends(get_agent_runner_service)]
AgentDepsDep = Annotated[AgentDeps, Depends(get_agent_deps)]
