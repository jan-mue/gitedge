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
async def test_ollama_durable_run(
    agent_model_resources: AgentModelResources,
    agent_runner: AgentRunnerService,
    agent_streams: AgentStreamStore,
) -> None:
    service = restate.Service("OllamaChatTest")

    @service.handler()
    async def run(_ctx: restate.Context, prompt: str) -> str:
        async with agent_model_resources(None) as (streams, model):
            agent_runner.streams = streams
            await agent_runner.run_agent(
                Agent(model),
                None,
                run_id="ollama-run",
                conversation_id="ollama-conversation",
                prompt=prompt,
                reasoning_effort="low",
            )
            return "done"

    async with restate.create_test_harness(
        restate.app([service], protocol="request_response"),
        restate_image=RESTATE_IMAGE,
        always_replay=True,
        disable_retries=True,
    ) as harness:
        assert (
            await harness.client.service_call(run, arg="Reply with a short greeting. Do not use any tools.")
        ) == "done"
    events = [json.loads(value) for value in await agent_streams.history("ollama-run")]
    assert events[0]["type"] == "RUN_STARTED"
    assert events[-1]["type"] == "RUN_FINISHED"
    assert any(event["type"] == "TEXT_MESSAGE_CONTENT" for event in events)
