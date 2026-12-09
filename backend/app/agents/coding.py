"""A coding agent with required sandbox resources and authorized forge tools."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic_ai import Agent
from pydantic_ai_harness.coder import Coder

from app.agents.forge import GitEdgeForge
from app.agents.restate import RestateToolOrdering, RestateWorkspaceErrors

if TYPE_CHECKING:
    import uuid

    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.models import Model

    from app.clients.blob_storage import BlobStorageClient
    from app.services.agent_forge import AgentForgeService


@dataclass(frozen=True, kw_only=True)
class AgentForgeScope:
    """Server-selected identity and repositories for one coding conversation."""

    user_id: uuid.UUID
    conversation_id: uuid.UUID
    repository_ids: tuple[uuid.UUID, ...]


@dataclass(kw_only=True)
class CodingAgentDeps:
    """Coding-only dependencies always include authorized forge access."""

    blobs: BlobStorageClient
    sandbox: AbstractCapability[CodingAgentDeps]
    forge: AgentForgeService
    forge_scope: AgentForgeScope


def create_coding_agent(deps: CodingAgentDeps, model: Model, instructions: str = "") -> Agent[CodingAgentDeps, str]:
    """Build only the coding agent's capabilities, with no setup dependency branches."""
    return Agent(
        model,
        deps_type=CodingAgentDeps,
        capabilities=[
            deps.sandbox,
            Coder(sub_agents=False),
            GitEdgeForge(),
            RestateToolOrdering(),
            RestateWorkspaceErrors(),
        ],
        instructions=instructions,
    )
