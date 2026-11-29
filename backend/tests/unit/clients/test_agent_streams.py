from typing import TYPE_CHECKING

from app.clients.agent_streams import AgentStreamStore

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


async def test_cancel_appends_to_the_run_cancellation_stream(mocker: MockerFixture) -> None:
    client = mocker.Mock()
    client.execute_command = mocker.AsyncMock()
    store = AgentStreamStore(client)

    await store.cancel("run-1")

    key = "agents:{run-1}:cancel"
    client.execute_command.assert_has_awaits(
        [
            mocker.call("XADD", key, "MAXLEN", 1, "*", "cancel", "1"),
            mocker.call("EXPIRE", key, 604800),
        ]
    )


async def test_wait_cancelled_blocks_on_the_redis_stream(mocker: MockerFixture) -> None:
    client = mocker.Mock()
    client.xread = mocker.AsyncMock(return_value=[("agents:{run-1}:cancel", [("1-0", {"cancel": "1"})])])
    store = AgentStreamStore(client)

    assert await store.wait_cancelled("run-1")
    client.xread.assert_awaited_once_with({"agents:{run-1}:cancel": "0-0"}, count=1, block=0)


async def test_cancelled_reads_the_stream_without_blocking(mocker: MockerFixture) -> None:
    client = mocker.Mock()
    client.xread = mocker.AsyncMock(return_value=[])
    store = AgentStreamStore(client)

    assert not await store.cancelled("run-1")
    client.xread.assert_awaited_once_with({"agents:{run-1}:cancel": "0-0"}, count=1)
