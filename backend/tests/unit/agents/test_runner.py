import asyncio
from typing import cast

from pydantic_ai import CancellationToken

from app.clients.agent_streams import AgentEventStore
from app.services.agent_runner import AgentRunnerService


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
