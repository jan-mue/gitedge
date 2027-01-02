"""Tests for Sentry configuration."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import sentry_sdk
from pydantic import HttpUrl
from redis.asyncio import Redis
from redis_fastapi import get_settings as get_redis_settings
from sentry_sdk.integrations.redis import RedisIntegration
from sentry_sdk.transport import Transport

from app.clients.cache import RedisCacheClient
from app.config import settings
from app.utils.sentry import init_sentry

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


def test_init_sentry_bounds_event_size(mocker: MockerFixture) -> None:
    """Keep error events small enough for the serverless runtime to upload them."""
    mocker.patch.object(settings, "SENTRY_DSN", HttpUrl("https://public@example.com/1"))
    mocker.patch.object(settings, "VERCEL_ENV", "preview")
    mocker.patch.object(settings, "CACHE_KIND", "auto")
    init = mocker.patch("app.utils.sentry.sentry_sdk.init")

    init_sentry()

    assert init.call_args.kwargs["include_local_variables"] is False
    assert init.call_args.kwargs["max_breadcrumbs"] == 50
    assert init.call_args.kwargs["max_request_body_size"] == "never"
    assert init.call_args.kwargs["max_value_length"] == 1024
    integration = next(i for i in init.call_args.kwargs["integrations"] if isinstance(i, RedisIntegration))
    assert integration.cache_prefixes == []


async def test_redis_cache_instrumentation(mocker: MockerFixture) -> None:
    mocker.patch.object(settings, "SENTRY_DSN", HttpUrl("https://public@example.invalid/1"))
    mocker.patch.object(settings, "VERCEL_ENV", "production")
    mocker.patch.object(settings, "CACHE_KIND", "redis")
    mocker.patch.object(get_redis_settings(), "prefix", "homelab")
    init = mocker.patch("app.utils.sentry.sentry_sdk.init")
    init_sentry()
    integration = next(i for i in init.call_args.kwargs["integrations"] if isinstance(i, RedisIntegration))
    assert integration.cache_prefixes == ["homelab:c:"]

    transport = mocker.Mock(spec=Transport)
    client = sentry_sdk.Client(
        dsn="https://public@example.invalid/1",
        transport=transport,
        traces_sample_rate=1.0,
        default_integrations=False,
        integrations=[integration],
    )
    async with Redis() as redis:
        pool = redis.connection_pool
        connection = pool.make_connection()
        mocker.patch.object(pool, "get_connection", new=mocker.AsyncMock(return_value=connection))
        mocker.patch.object(pool, "release", new=mocker.AsyncMock())
        mocker.patch.object(
            redis, "_send_command_parse_response", new=mocker.AsyncMock(side_effect=[None, True, b'"hit"', b"ref"])
        )
        cache = RedisCacheClient(redis)
        try:
            with sentry_sdk.new_scope() as scope:
                scope.set_client(client)
                with sentry_sdk.start_transaction(name="test"):
                    assert await cache.get("tree:main", group="repo:test") is None
                    await cache.set("tree:main", "hit", ttl=60, group="repo:test")
                    assert await cache.get("tree:main", group="repo:test") == "hit"
                    assert await redis.get("refs:main") == b"ref"
                client.flush()
        finally:
            client.close()

    spans = [
        span
        for call in transport.capture_envelope.call_args_list
        for item in call.args[0].items
        if item.type == "transaction"
        for span in item.payload.json["spans"]
        if span["op"].startswith("cache.")
    ]
    assert [span["op"] for span in spans] == ["cache.get", "cache.put", "cache.get"]
    assert spans[0]["data"]["cache.hit"] is False
    assert spans[2]["data"]["cache.hit"] is True
    assert spans[2]["data"]["cache.item_size"] == len(b'"hit"')


@pytest.mark.parametrize(
    ("explicit_release", "commit_sha", "expected"),
    [
        (None, "0123456789abcdef0123456789abcdef01234567", "0123456789abcdef0123456789abcdef01234567"),
        ("homelab-1.0", "0123456789abcdef0123456789abcdef01234567", "homelab-1.0"),
        ("homelab-1.0", None, "homelab-1.0"),
        (None, None, None),
        ("", "", None),
    ],
)
def test_init_sentry_release(
    mocker: MockerFixture, explicit_release: str | None, commit_sha: str | None, expected: str | None
) -> None:
    mocker.patch.object(settings, "SENTRY_DSN", HttpUrl("https://public@example.invalid/1"))
    mocker.patch.object(settings, "VERCEL_ENV", "production")
    mocker.patch.object(settings, "CACHE_KIND", "auto")
    mocker.patch.object(settings, "SENTRY_RELEASE", explicit_release)
    mocker.patch.object(settings, "VERCEL_GIT_COMMIT_SHA", commit_sha)
    init = mocker.patch("app.utils.sentry.sentry_sdk.init")

    init_sentry()

    assert init.call_args.kwargs["release"] == expected
