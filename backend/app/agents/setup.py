"""A setup agent that prepares environments without access to GitEdge publication tools."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic_ai import Agent
from pydantic_ai_harness.coder import Coder

from app.agents.restate import RestateToolOrdering, RestateWorkspaceErrors

if TYPE_CHECKING:
    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.models import Model


@dataclass(kw_only=True)
class SetupAgentDeps:
    """Setup agents receive a sandbox without GitEdge operations."""

    sandbox: AbstractCapability[SetupAgentDeps]


def create_setup_agent(deps: SetupAgentDeps, model: Model, instructions: str = "") -> Agent[SetupAgentDeps, str]:
    """Build only setup capabilities; this agent never has GitEdge credentials or tools."""
    return Agent(
        model,
        name="GitEdge Setup",
        deps_type=SetupAgentDeps,
        capabilities=[deps.sandbox, Coder(sub_agents=False), RestateToolOrdering(), RestateWorkspaceErrors()],
        instructions=instructions,
    )
