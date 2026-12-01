"""Internal contract for resolving one authorized agent run's resources."""

import uuid

from pydantic import BaseModel, Field


class AgentTurnRequest(BaseModel):
    """Server-selected identity, conversation, and compute scope for one run."""

    run_id: str
    session_id: str
    user_id: uuid.UUID
    prompt: str
    model: str
    instructions: str
    repository_ids: list[uuid.UUID] = Field(default_factory=list)
    coding: bool = False
