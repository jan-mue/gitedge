"""Restate endpoint for one durable chat run."""

import re
from functools import cache
from typing import TYPE_CHECKING

import restate
from uncalled_for import FailedDependency, Provided

from app.agents.dependencies import AgentDepsDep, AgentRunnerServiceDep, inject
from app.config import settings
from app.utils.tracing import flush_tracing

if TYPE_CHECKING:
    from starlette.types import ASGIApp

PRODUCTION_SERVICE_NAME = "GitEdgeAgentRuns"
PREVIEW_SERVICE_PREFIX = f"{PRODUCTION_SERVICE_NAME}Preview"
_INVALID_SERVICE_NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9_.-]+")


def preview_service_name(git_commit_ref: str | None) -> str:
    """Return the branch-scoped service name for a preview deployment."""
    ref = (git_commit_ref or "").strip()
    slug = _INVALID_SERVICE_NAME_CHARACTERS.sub("-", ref).strip("-._")
    if not slug:
        raise RuntimeError("VERCEL_GIT_COMMIT_REF is required for preview deployments")
    return f"{PREVIEW_SERVICE_PREFIX}-{slug}"


def restate_service_name(vercel_env: str | None, git_commit_ref: str | None) -> str:
    """Return the shared name in production and a branch-scoped name in preview."""
    return preview_service_name(git_commit_ref) if vercel_env == "preview" else PRODUCTION_SERVICE_NAME


agent_runs = restate.Service(
    restate_service_name(settings.VERCEL_ENV, settings.VERCEL_GIT_COMMIT_REF),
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
