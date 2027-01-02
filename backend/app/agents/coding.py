"""A coding agent with required sandbox resources and authorized GitEdge tools."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from pydantic_ai import Agent
from pydantic_ai_harness.coder import Coder
from pydantic_ai_harness.shell import Shell

from app.agents.gitedge_capability import GitEdge, GitEdgeDeps
from app.agents.restate import RestateToolOrdering, RestateWorkspaceErrors
from app.clients.agent_repositories import git_environment

if TYPE_CHECKING:
    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.models import Model

    from app.entities.repositories import Repository


@dataclass(kw_only=True)
class CodingAgentDeps(GitEdgeDeps):
    """Coding-only dependencies always include authorized GitEdge access."""

    sandbox: AbstractCapability[CodingAgentDeps]
    repositories: list[Repository]


def create_coding_agent(deps: CodingAgentDeps, model: Model, instructions: str = "") -> Agent[CodingAgentDeps, str]:
    """Build a coding agent with temporary Git credentials for the selected repositories."""
    env, secrets = git_environment(deps.user.id, deps.repositories, write=True)

    def with_git(cap: AbstractCapability[CodingAgentDeps]) -> AbstractCapability[CodingAgentDeps]:
        if not isinstance(cap, Shell):
            return cap
        return replace(cap, env={**(cap.env or {}), **env}, secret_env={**(cap.secret_env or {}), **secrets})

    coder = Coder[CodingAgentDeps](sub_agents=False).visit_and_replace(with_git)
    if coder is None:
        raise RuntimeError("Missing coding capabilities")
    return Agent(
        model,
        name="GitEdge Coding",
        deps_type=CodingAgentDeps,
        capabilities=[deps.sandbox, coder, GitEdge(), RestateToolOrdering(), RestateWorkspaceErrors()],
        instructions=instructions,
    )
