"""A JSON cache in Redis. Every method treats a Redis failure as a cache miss, so a
Redis outage slows reads down but never breaks them."""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any, Protocol

from fastapi import Depends, Request

log = logging.getLogger(__name__)


class Cache(Protocol):
    async def get(self, key: str) -> Any | None: ...
    async def set(self, key: str, value: Any) -> None: ...
    async def delete(self, *keys: str) -> None: ...
    async def ping(self) -> bool: ...


class NullCache:
    """The cache when REDIS_URL isn't set: every read misses."""

    async def get(self, key: str) -> Any | None:
        return None

    async def set(self, key: str, value: Any) -> None:
        return None

    async def delete(self, *keys: str) -> None:
        return None

    async def ping(self) -> bool:
        return False


class RedisCache:
    def __init__(self, client: Any, ttl_seconds: int, prefix: str = "chat-agent:") -> None:
        self._client = client
        self._ttl = ttl_seconds
        self._prefix = prefix

    async def get(self, key: str) -> Any | None:
        try:
            raw = await self._client.get(self._prefix + key)
        except Exception as error:
            log.warning("Redis read failed: %s", type(error).__name__)
            return None
        return json.loads(raw) if raw is not None else None

    async def set(self, key: str, value: Any) -> None:
        try:
            await self._client.set(self._prefix + key, json.dumps(value), ex=self._ttl)
        except Exception as error:
            log.warning("Redis write failed: %s", type(error).__name__)

    async def delete(self, *keys: str) -> None:
        try:
            await self._client.delete(*(self._prefix + k for k in keys))
        except Exception as error:
            log.warning("Redis delete failed: %s", type(error).__name__)

    async def ping(self) -> bool:
        try:
            return bool(await self._client.ping())
        except Exception:
            return False

    async def close(self) -> None:
        await self._client.aclose()


def make_cache(url: str | None, ttl_seconds: int) -> Cache:
    if not url:
        return NullCache()
    from redis.asyncio import Redis

    client = Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
    return RedisCache(client, ttl_seconds)


def get_cache(request: Request) -> Cache:
    cache: Cache = request.app.state.cache
    return cache


CacheDep = Annotated[Cache, Depends(get_cache)]
