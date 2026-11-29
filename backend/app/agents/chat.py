"""A simple sandbox-free chat agent with no external tools."""

from typing import TYPE_CHECKING

from pydantic_ai import Agent, AgentRunResult

from app.agents.dependencies import AgentDeps
from app.agents.providers import resolve_model
from app.agents.restate import RestateToolOrdering
from app.agents.runner import run_agent

if TYPE_CHECKING:
    from pydantic_ai.conversation import Conversation
    from pydantic_ai.models import Model

DEFAULT_INSTRUCTIONS = (
    "You are GitEdge's helpful assistant. Answer clearly and concisely in Markdown. "
    "You cannot read repositories, run commands, or access the network."
)


def create_chat_agent(model: str | Model, instructions: str = "") -> Agent[AgentDeps, str]:
    """Build the default chat agent without tools or compute capabilities."""
    return Agent(
        resolve_model(model) if isinstance(model, str) else model,
        deps_type=AgentDeps,
        capabilities=[RestateToolOrdering()],
        instructions=instructions or DEFAULT_INSTRUCTIONS,
    )


async def run_chat_agent(
    deps: AgentDeps,
    *,
    run_id: str,
    session_id: str,
    prompt: str,
    model: str | Model,
    instructions: str = "",
    conversation: Conversation | None = None,
    finish_stream: bool = True,
) -> AgentRunResult:
    """Run the chat agent with durable, replayable AG-UI output."""
    return await run_agent(
        create_chat_agent(model, instructions),
        deps,
        run_id=run_id,
        session_id=session_id,
        prompt=prompt,
        conversation=conversation,
        finish_stream=finish_stream,
    )
