"""Repository response caches must isolate identical keys between repositories."""

import json
from typing import TYPE_CHECKING

import sentry_sdk
from sentry_sdk.transport import Transport

from app.clients.cache import VercelCacheClient

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


async def test_vercel_cache_scopes_keys_and_keeps_invalidation_tags(mocker: MockerFixture) -> None:
    values: dict[str, str] = {}
    sdk = mocker.patch("app.clients.cache.AsyncRuntimeCache").return_value

    async def get(key: str) -> str | None:
        return values.get(key)

    async def put(key: str, value: str, _options: dict) -> None:
        values[key] = value

    sdk.get = mocker.AsyncMock(side_effect=get)
    sdk.set = mocker.AsyncMock(side_effect=put)
    sdk.expire_tag = mocker.AsyncMock()
    cache = VercelCacheClient("test")
    await cache.set("tree:main", "private", ttl=60, group="repo:owner/private")
    await cache.set("tree:main", "public", ttl=60, group="repo:owner/public")
    assert await cache.get("tree:main", group="repo:owner/private") == "private"
    assert await cache.get("tree:main", group="repo:owner/public") == "public"
    assert await cache.get("tree:main", group="repo:other/missing") is None
    assert sdk.set.await_args.args[2] == {"ttl": 60, "tags": ["repo:owner/public"]}
    await cache.invalidate("repo:owner/private")
    sdk.expire_tag.assert_awaited_once_with("repo:owner/private")


async def test_vercel_cache_traces_hits_misses_sizes_and_errors(mocker: MockerFixture) -> None:
    sdk = mocker.patch("app.clients.cache.AsyncRuntimeCache").return_value
    sdk.get = mocker.AsyncMock(side_effect=[None, "", "é", OSError("cache unavailable")])
    sdk.set = mocker.AsyncMock(side_effect=[None, OSError("cache unavailable")])
    transport = mocker.Mock(spec=Transport)
    client = sentry_sdk.Client(
        dsn="https://public@example.invalid/1",
        transport=transport,
        traces_sample_rate=1.0,
        default_integrations=False,
    )
    cache = VercelCacheClient("test")
    key, group = "tree:private-branch:private-path", "repo:private-owner/private-repo"
    try:
        with sentry_sdk.new_scope() as scope:
            scope.set_client(client)
            with sentry_sdk.start_transaction(name="test"):
                assert await cache.get(key, group=group) is None
                assert await cache.get(key, group=group) == ""
                await cache.set(key, "é", ttl=60, group=group)
                assert await cache.get(key, group=group) == "é"
                assert await cache.get(key, group=group) is None
                await cache.set(key, "é", ttl=60, group=group)
            client.flush()
    finally:
        client.close()

    spans = [
        span
        for call in transport.capture_envelope.call_args_list
        for item in call.args[0].items
        if item.type == "transaction"
        for span in item.payload.json["spans"]
    ]
    assert [span["op"] for span in spans] == [
        "cache.get",
        "cache.get",
        "cache.put",
        "cache.get",
        "cache.get",
        "cache.put",
    ]
    assert all(span["data"]["cache.key"] == ["tree"] for span in spans)
    assert spans[0]["data"]["cache.hit"] is False
    assert spans[1]["data"]["cache.hit"] is True
    assert spans[1]["data"]["cache.item_size"] == 0
    assert spans[2]["data"]["cache.item_size"] == 2
    assert spans[3]["data"]["cache.hit"] is True
    assert spans[3]["data"]["cache.item_size"] == 2
    assert "cache.hit" not in spans[4]["data"]
    assert spans[4]["status"] == "internal_error"
    assert "cache.item_size" not in spans[5]["data"]
    assert spans[5]["status"] == "internal_error"
    assert "private-" not in json.dumps(spans)
