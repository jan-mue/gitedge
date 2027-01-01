"""Cache client for derived repository responses.

Git content is mostly static or immutable, so responses such as tree listings,
highlighted files and commit details are cached in a shared cache instead of
recomputing them (and reloading repository data) on every request. Entries are
grouped by repository so a push can invalidate a whole repository at once.

Two backends are available: Redis (via fastapi-redis-sdk) for local development
and tests, and the Vercel Runtime Cache for deployed environments.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Literal, override

import sentry_sdk
from redis_fastapi import CacheBackend
from vercel.cache import RuntimeCacheError
from vercel.functions import AsyncRuntimeCache

from app.config import settings

if TYPE_CHECKING:
    from redis_fastapi.deps import AsyncClient

logger = logging.getLogger(__name__)


class AbstractCacheClient(ABC):
    """Async cache with group-based invalidation."""

    @abstractmethod
    async def get(self, key: str, *, group: str) -> str | None:
        """Return a cached value.

        Args:
            key: Cache key within the group.
            group: Group used for bulk invalidation (e.g. a repository).

        Returns:
            The cached value, or None on a miss.
        """

    @abstractmethod
    async def set(self, key: str, value: str, *, ttl: int, group: str) -> None:
        """Store a value.

        Args:
            key: Cache key within the group.
            value: String value to store.
            ttl: Time to live in seconds.
            group: Group used for bulk invalidation (e.g. a repository).
        """

    @abstractmethod
    async def invalidate(self, group: str) -> None:
        """Drop every entry in a group.

        Args:
            group: Group to invalidate.
        """


class NoopCacheClient(AbstractCacheClient):
    """Cache that never stores anything."""

    @override
    async def get(self, key: str, *, group: str) -> str | None:
        """Return None.

        Args:
            key: Cache key within the group.
            group: Group used for bulk invalidation.

        Returns:
            Always None.
        """
        return None

    @override
    async def set(self, key: str, value: str, *, ttl: int, group: str) -> None:
        """Do nothing.

        Args:
            key: Cache key within the group.
            value: String value to store.
            ttl: Time to live in seconds.
            group: Group used for bulk invalidation.
        """

    @override
    async def invalidate(self, group: str) -> None:
        """Do nothing.

        Args:
            group: Group to invalidate.
        """


class RedisCacheClient(AbstractCacheClient):
    """Redis-backed cache using fastapi-redis-sdk."""

    def __init__(self, redis: AsyncClient) -> None:
        """Initialize the Redis cache client.

        Args:
            redis: Async Redis client backed by the shared connection pool.
        """
        self._backend = CacheBackend(redis)

    @override
    async def get(self, key: str, *, group: str) -> str | None:
        """Return a cached value.

        Args:
            key: Cache key within the group.
            group: Group used for bulk invalidation.

        Returns:
            The cached value, or None on a miss or error.
        """
        value = await self._backend.get(key, eviction_group=group)
        return value if isinstance(value, str) else None

    @override
    async def set(self, key: str, value: str, *, ttl: int, group: str) -> None:
        """Store a value.

        Args:
            key: Cache key within the group.
            value: String value to store.
            ttl: Time to live in seconds.
            group: Group used for bulk invalidation.
        """
        await self._backend.set(key, value, ttl=ttl, eviction_group=group)

    @override
    async def invalidate(self, group: str) -> None:
        """Drop every entry in a group.

        Args:
            group: Group to invalidate.
        """
        await self._backend.delete_group(group)


class VercelCacheClient(AbstractCacheClient):
    """Cache backed by the Vercel Runtime Cache."""

    def __init__(self, namespace: str) -> None:
        """Initialize the Vercel cache client.

        Args:
            namespace: Namespace prefixed to every cache key.
        """
        self._cache = AsyncRuntimeCache(namespace=namespace)

    @override
    async def get(self, key: str, *, group: str) -> str | None:
        """Return a cached value.

        Args:
            key: Cache key within the group.
            group: Group used for bulk invalidation.

        Returns:
            The cached value, or None on a miss or error.
        """
        try:
            with sentry_sdk.start_span(op="cache.get", name="Vercel Runtime Cache") as span:
                span.set_data("cache.key", [key.partition(":")[0]])
                value = await self._cache.get(f"v2:{group}:{key}")
                if isinstance(value, str):
                    span.set_data("cache.hit", True)
                    span.set_data("cache.item_size", len(value.encode()))
                    return value
                span.set_data("cache.hit", False)
                return None
        except (RuntimeCacheError, OSError) as e:
            logger.warning("Vercel cache get failed for %s: %s", key, e)
            return None

    @override
    async def set(self, key: str, value: str, *, ttl: int, group: str) -> None:
        """Store a value.

        Args:
            key: Cache key within the group.
            value: String value to store.
            ttl: Time to live in seconds.
            group: Group used for bulk invalidation (stored as a cache tag).
        """
        try:
            with sentry_sdk.start_span(op="cache.put", name="Vercel Runtime Cache") as span:
                span.set_data("cache.key", [key.partition(":")[0]])
                await self._cache.set(f"v2:{group}:{key}", value, {"ttl": ttl, "tags": [group]})
                span.set_data("cache.item_size", len(value.encode()))
        except (RuntimeCacheError, OSError) as e:
            logger.warning("Vercel cache set failed for %s: %s", key, e)

    @override
    async def invalidate(self, group: str) -> None:
        """Expire every entry tagged with a group.

        Args:
            group: Group to invalidate.
        """
        try:
            await self._cache.expire_tag(group)
        except (RuntimeCacheError, OSError) as e:
            logger.warning("Vercel cache invalidate failed for %s: %s", group, e)


def cache_backend_kind() -> Literal["none", "redis", "vercel"]:
    """Resolve the configured cache backend, expanding ``"auto"``.

    Returns:
        The effective cache backend.
    """
    kind = settings.CACHE_KIND
    if kind == "auto":
        return "vercel" if settings.VERCEL_ENV != "development" else "redis"
    return kind


def uses_redis_cache() -> bool:
    """Check whether the cache is backed by Redis.

    Returns:
        True if the effective cache backend is Redis.
    """
    return cache_backend_kind() == "redis"
