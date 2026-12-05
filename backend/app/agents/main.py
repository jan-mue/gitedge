"""Restate endpoint for one durable chat run."""

from functools import cache
from typing import TYPE_CHECKING

import restate
from uncalled_for import FailedDependency, Provided

from app.agents.dependencies import AgentDepsDep, AgentRunnerServiceDep, inject
from app.config import settings
from app.utils.tracing import flush_tracing

if TYPE_CHECKING:
    from starlette.types import ASGIApp


agent_runs = restate.Service(
    "GitEdgeAgentRuns",
    invocation_retry_policy=restate.InvocationRetryPolicy(max_attempts=3, on_max_attempts="pause"),
)


@agent_runs.handler()
@inject
async def run(
    ctx: restate.Context,
    run_id: str,
    runner: AgentRunnerServiceDep = Provided,
    deps: AgentDepsDep = Provided,
) -> str:
    """Delegate the authorized run to the durable agent runner service."""
    if isinstance(runner, FailedDependency):
        raise runner.error
    if isinstance(deps, FailedDependency):
        raise deps.error
    try:
        return await runner.run(ctx, run_id, deps)
    finally:
        flush_tracing()


@cache
def restate_app() -> ASGIApp:
    """Expose a signed request-response ASGI endpoint compatible with Vercel Functions."""
    keys = [settings.RESTATE_IDENTITY_PUBLIC_KEY] if settings.RESTATE_IDENTITY_PUBLIC_KEY else []
    if settings.VERCEL_ENV != "development" and not keys:
        raise RuntimeError("Restate endpoint identity verification is required")
    return restate.app(services=[agent_runs], protocol="request_response", identity_keys=keys)
