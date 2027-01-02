from typing import TYPE_CHECKING

import pytest
import sentry_sdk
from pydantic import ValidationError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from app.agents.titles import ConversationTitle, generate_conversation_title

if TYPE_CHECKING:
    from pydantic_ai.messages import ModelMessage
    from pydantic_ai.models.function import AgentInfo


async def test_generate_conversation_title_normalizes_output_and_scopes_trace() -> None:
    async def respond(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert sentry_sdk.get_current_scope().get_conversation_id() == "conversation-1"
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, {"title": "  Investigate failing tests  "})]
        )

    with sentry_sdk.new_scope() as scope:
        scope.set_conversation_id("outer-conversation")
        title = await generate_conversation_title(
            FunctionModel(respond), "Why are the integration tests failing?", conversation_id="conversation-1"
        )
        assert scope.get_conversation_id() == "outer-conversation"

    assert title == "Investigate failing tests"


def test_conversation_title_rejects_output_that_is_too_long() -> None:
    with pytest.raises(ValidationError):
        ConversationTitle(title="x" * 101)
