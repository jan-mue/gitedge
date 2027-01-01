"""A coding agent with required sandbox resources and authorized GitEdge tools."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic_ai import Agent
from pydantic_ai_harness.coder import Coder
from pydantic_ai_harness.shell import Shell

from app.agents.restate import RestateToolOrdering, RestateWorkspaceErrors
from app.clients.agent_repositories import git_environment

if TYPE_CHECKING:
    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.models import Model

    from app.agents.gitedge import GitEdge
    from app.entities.repositories import Repository


@dataclass(kw_only=True)
class CodingAgentDeps:
    """Coding-only dependencies always include authorized GitEdge access."""

    sandbox: AbstractCapability[CodingAgentDeps]
    gitedge: GitEdge[CodingAgentDeps]


def create_coding_agent(
    deps: CodingAgentDeps, model: Model, repositories: list[Repository], instructions: str = ""
) -> Agent[CodingAgentDeps, str]:
    """Build only the coding agent's capabilities, with no setup dependency branches."""
    coder = Coder[CodingAgentDeps](sub_agents=False)
    shell = next(capability for capability in coder.capabilities if isinstance(capability, Shell))
    shell.env, shell.secret_env = git_environment(deps.gitedge.scope.user_id, repositories, write=True)
    return Agent(
        model,
        name="GitEdge Coding",
        deps_type=CodingAgentDeps,
        capabilities=[
            deps.sandbox,
            coder,
            deps.gitedge,
            RestateToolOrdering(),
            RestateWorkspaceErrors(),
        ],
        instructions=instructions,
    )
