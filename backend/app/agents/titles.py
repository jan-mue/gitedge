"""Generate compact conversation titles from the first user prompt."""

from __future__ import annotations

from typing import TYPE_CHECKING

import sentry_sdk
from pydantic import BaseModel, Field, ValidationInfo, field_validator
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

if TYPE_CHECKING:
    from pydantic_ai.models import Model


class ConversationTitle(BaseModel):
    """A compact title generated for a conversation."""

    title: str = Field(min_length=1, max_length=100)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str, info: ValidationInfo) -> str:
        """Prevent model output from injecting controls or multiline text."""
        cleaned = " ".join(
            "".join(character for character in value if character.isprintable() or character.isspace()).split()
        )
        cleaned = cleaned.strip(" \"'")
        if not cleaned:
            raise ValueError(f"{info.field_name} must contain printable text")
        return cleaned


async def generate_conversation_title(model: Model, prompt: str, *, conversation_id: str) -> str:
    """Generate a short, specific conversation title from its first prompt."""
    agent = Agent(
        model,
        name="GitEdge Conversation Title",
        output_type=ConversationTitle,
        instructions=(
            "Create a concise, specific title for a conversation that starts with the user's message. "
            "Use at most eight words. Return only a title without quotes or ending punctuation."
        ),
    )
    with sentry_sdk.new_scope() as scope:
        scope.set_conversation_id(conversation_id)
        result = await agent.run(prompt, model_settings=ModelSettings(thinking=False, max_tokens=1024))
    return result.output.title
