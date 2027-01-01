import asyncio
from typing import TYPE_CHECKING, cast

import sentry_sdk
from pydantic_ai import CancellationToken
from pydantic_ai.models.test import TestModel
from sentry_sdk.transport import Transport

from app.agents.chat import AgentDeps
from app.clients.agent_streams import AgentEventStore
from app.services.agent_runner import AgentRunnerService
from tests.unit.utils.fakes import FakeAgentEventStore

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic_ai.messages import ModelResponse
    from pytest_mock import MockerFixture
    from restate import RunOptions


class Streams:
    """Redis cancellation stream as seen by the Restate watcher."""

    def __init__(self, released: asyncio.Event | None = None) -> None:
        self.released = released
        self.run_id: str | None = None

    async def wait_cancelled(self, run_id: str, /) -> bool:
        self.run_id = run_id
        if self.released is not None:
            await self.released.wait()
        return True


async def test_cancellation_request_cancels_the_token() -> None:
    token = CancellationToken()
    streams = Streams()
    await AgentRunnerService.watch_cancellation(cast(AgentEventStore, streams), "run-1", token)
    assert token.cancelled
    assert streams.run_id == "run-1"


async def test_watcher_blocks_until_cancellation_arrives() -> None:
    released = asyncio.Event()
    token = CancellationToken()
    watcher = asyncio.create_task(
        AgentRunnerService.watch_cancellation(cast(AgentEventStore, Streams(released)), "run-1", token)
    )
    await asyncio.sleep(0)
    assert not token.cancelled
    released.set()
    await watcher
    assert token.cancelled


async def test_durable_agent_trace_groups_runs_by_conversation(mocker: MockerFixture) -> None:
    async def run_model(
        _name: str, action: Callable[[], Awaitable[ModelResponse]], _options: RunOptions
    ) -> ModelResponse:
        return await action()

    context = mocker.Mock()
    context.run_typed = mocker.AsyncMock(side_effect=run_model)
    mocker.patch("restate.ext.pydantic._model.current_context", return_value=context)
    transport = mocker.Mock(spec=Transport)
    client = sentry_sdk.Client(
        dsn="https://public@example.invalid/1",
        transport=transport,
        traces_sample_rate=1.0,
        default_integrations=False,
    )
    try:
        with sentry_sdk.new_scope() as scope:
            scope.set_client(client)
            with sentry_sdk.start_transaction(name="test"):
                result = await AgentRunnerService.run_chat_agent(
                    AgentDeps(streams=FakeAgentEventStore()),
                    run_id="run-1",
                    conversation_id="conversation-1",
                    prompt="synthetic prompt",
                    model=TestModel(),
                    reasoning_effort="none",
                )
                assert result.output == "success (no tool calls)"
                assert scope.get_conversation_id() is None
            client.flush()
    finally:
        client.close()

    spans = [
        span
        for call in transport.capture_envelope.call_args_list
        for item in call.args[0].items
        if item.type == "span"
        for span in item.payload.json["items"]
    ]
    assert len(spans) == 1
    assert spans[0]["name"] == "invoke_agent GitEdge Chat"
    attributes = spans[0]["attributes"]
    assert attributes["sentry.op"]["value"] == "gen_ai.invoke_agent"
    assert attributes["gen_ai.agent.name"]["value"] == "GitEdge Chat"
    assert attributes["gen_ai.conversation.id"]["value"] == "conversation-1"
    assert "gen_ai.request.messages" not in attributes
