"""Verify atomic updates against a real Redis server."""

import asyncio
import json
from typing import TYPE_CHECKING

import pytest

from app.clients.redis import _COMPARE_AND_SET, RedisClient

if TYPE_CHECKING:
    from collections.abc import Mapping

    import redis.asyncio as aioredis

    from app.clients.redis import AbstractRedisClient


@pytest.fixture
def adapter(redis_client: aioredis.Redis) -> AbstractRedisClient:
    """Wrap the real connection in the production Redis adapter."""
    return RedisClient(redis_client)


async def script(
    redis_client: aioredis.Redis, expected: Mapping[str, str | None], updates: Mapping[str, str | None]
) -> bool:
    """Run the REST adapter's Lua script directly on the real server."""
    keys = list(dict.fromkeys([*expected, *updates]))
    result = await redis_client.eval(_COMPARE_AND_SET, len(keys), *keys, json.dumps(expected), json.dumps(updates))
    return bool(result)


async def test_atomic_updates_reject_conflicts_and_checkpoint_reuse(adapter: AbstractRedisClient) -> None:
    """Failed conditions leave every key intact; successful updates include deletions."""
    await adapter.set("base", "base-sha")
    await adapter.set("head", "head-sha")
    expected = {"base": "base-sha", "head": "head-sha", "checkpoint": None}
    updates = {"base": "merged-sha", "head": None, "checkpoint": "saved-result"}
    assert not await adapter.compare_and_set({**expected, "head": "stale-sha"}, updates)
    assert await adapter.get("base") == b"base-sha"
    assert await adapter.get("head") == b"head-sha"
    assert await adapter.get("checkpoint") is None
    assert await adapter.compare_and_set(expected, updates)
    assert await adapter.get("base") == b"merged-sha"
    assert await adapter.get("head") is None
    assert await adapter.get("checkpoint") == b"saved-result"
    await adapter.set("base", "base-sha")
    await adapter.set("head", "head-sha")
    assert not await adapter.compare_and_set(expected, updates)
    assert await adapter.get("base") == b"base-sha"
    assert await adapter.get("head") == b"head-sha"


async def test_concurrent_atomic_updates_have_one_winner(adapter: AbstractRedisClient) -> None:
    """Competing publications cannot both advance the same revision."""
    await adapter.set("base", "original")
    results = await asyncio.gather(
        adapter.compare_and_set({"base": "original"}, {"base": "first"}),
        adapter.compare_and_set({"base": "original"}, {"base": "second"}),
    )
    assert sorted(results) == [False, True]
    assert await adapter.get("base") == (b"first" if results[0] else b"second")


async def test_rest_script_rejects_conflicts_and_applies_deletions(redis_client: aioredis.Redis) -> None:
    """The Upstash script has the same atomic semantics on a real server."""
    await redis_client.set("base", "base-sha")
    expected = {"base": "base-sha", "checkpoint": None}
    updates = {"base": "merged-sha", "checkpoint": "saved-result"}
    assert not await script(redis_client, {**expected, "base": "stale-sha"}, updates)
    assert await redis_client.get("base") == b"base-sha"
    assert await redis_client.get("checkpoint") is None
    assert await script(redis_client, expected, updates)
    assert await redis_client.get("base") == b"merged-sha"
    assert await redis_client.get("checkpoint") == b"saved-result"
