"""Internal contract for resolving one authorized agent run's resources."""

import uuid

from pydantic import BaseModel

from app.schemas.agents import ReasoningEffort


class AgentRunRequest(BaseModel):
    """Server-selected identity and conversation scope for one run."""

    run_id: str
    conversation_id: str
    user_id: uuid.UUID
    prompt: str
    model: str
    reasoning_effort: ReasoningEffort
