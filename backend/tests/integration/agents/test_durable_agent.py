import json
from typing import TYPE_CHECKING

import pytest
import restate
from pydantic_ai import Agent

from tests.integration.agents.containers import RESTATE_IMAGE

if TYPE_CHECKING:
    from app.clients.agent_streams import AgentStreamStore
    from app.services.agent_runner import AgentRunnerService
    from tests.integration.agents.conftest import AgentModelResources


@pytest.mark.flaky(reruns=2)
async def test_restate_agent_tokens(
    agent_model_resources: AgentModelResources,
    agent_runner: AgentRunnerService,
    agent_streams: AgentStreamStore,
) -> None:
    service = restate.Service("TestChatAgent")

    @service.handler()
    async def run(_ctx: restate.Context, prompt: str) -> str:
        async with agent_model_resources(None) as (streams, model):
            agent_runner.streams = streams
            result = await agent_runner.run_agent(
                Agent(model),
                None,
                run_id="run-1",
                conversation_id="conversation-1",
                prompt=prompt,
                reasoning_effort="low",
            )
            return str(len(result.all_messages()))

    async with restate.create_test_harness(
        restate.app([service], protocol="request_response"),
        restate_image=RESTATE_IMAGE,
        always_replay=True,
        disable_retries=True,
    ) as harness:
        result = await harness.client.service_call(run, arg="Reply with hello. Do not use any tools.")
    assert int(result) >= 2
    types = [json.loads(value)["type"] for value in await agent_streams.history("run-1")]
    assert types[0] == "RUN_STARTED"
    assert types[-1] == "RUN_FINISHED"
    assert "TEXT_MESSAGE_CONTENT" in types
