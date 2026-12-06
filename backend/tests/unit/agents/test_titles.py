import pytest
from pydantic import ValidationError
from pydantic_ai.models.test import TestModel

from app.agents.titles import ConversationTitle, generate_conversation_title


async def test_generate_conversation_title_normalizes_model_output() -> None:
    model = TestModel(custom_output_args={"title": "  Investigate failing tests  "})

    title = await generate_conversation_title(model, "Why are the integration tests failing?")

    assert title == "Investigate failing tests"


def test_conversation_title_rejects_output_that_is_too_long() -> None:
    with pytest.raises(ValidationError):
        ConversationTitle(title="x" * 101)
