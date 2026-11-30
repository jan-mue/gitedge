"""Internal contract for resolving one authorized agent run's resources."""

import uuid

from pydantic import BaseModel


class AgentTurnRequest(BaseModel):
    """Server-selected identity and conversation scope for one run."""

    run_id: str
    conversation_id: str
    user_id: uuid.UUID
    prompt: str
    model: str
