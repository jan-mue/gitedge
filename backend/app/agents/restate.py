"""Compatibility hooks for the Restate PydanticAI bridge."""

from typing import TYPE_CHECKING, override

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import AgentDepsT
from restate.ext.pydantic._utils import current_state
from restate.ext.turnstile import Turnstile

if TYPE_CHECKING:
    from pydantic_ai.messages import ModelResponse
    from pydantic_ai.models import ModelRequestContext
    from pydantic_ai.tools import RunContext


class RestateToolOrdering(AbstractCapability[AgentDepsT]):
    """Restore streamed-tool ordering omitted by restate-sdk 1.5.2-1.5.4.

    The hook runs outside the journaled model call, so it also reconstructs
    ordering when Restate replays a completed response without its callback.
    Keep the SDK's own turnstile rather than replacing its tool execution.
    """

    @override
    async def after_model_request(
        self,
        ctx: RunContext[AgentDepsT],
        *,
        request_context: ModelRequestContext,
        response: ModelResponse,
    ) -> ModelResponse:
        current_state().turnstile = Turnstile([call.tool_call_id for call in response.tool_calls])
        return response
