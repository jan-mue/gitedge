"""A simple sandbox-free chat agent with no external tools."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic_ai import Agent

from app.agents.providers import resolve_model

if TYPE_CHECKING:
    from pydantic_ai.models import Model

    from app.clients.agent_streams import AgentEventStore

DEFAULT_INSTRUCTIONS = (
    "You are GitEdge's helpful assistant. Answer clearly and concisely in Markdown. "
    "You cannot read repositories, run commands, or access the network."
)


@dataclass(kw_only=True)
class AgentDeps:
    """Resources available to a sandbox-free chat agent."""

    streams: AgentEventStore


def create_chat_agent(model: str | Model, instructions: str = "") -> Agent[AgentDeps, str]:
    """Build the default chat agent without tools or compute capabilities."""
    return Agent(
        resolve_model(model) if isinstance(model, str) else model,
        deps_type=AgentDeps,
        instructions=instructions or DEFAULT_INSTRUCTIONS,
    )
