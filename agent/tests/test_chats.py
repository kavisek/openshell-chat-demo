"""Chat history tests that need no database: the cache, and the API with history
turned off."""

from __future__ import annotations

import asyncio
from typing import Any

from agent.cache import NullCache, RedisCache
from tests.conftest import FakeSandboxClient
from tests.test_api import FakeSessions, make_client


class BrokenRedis:
    async def get(self, key: str) -> Any:
        raise ConnectionError("down")

    async def set(self, *args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("down")

    async def delete(self, *keys: str) -> Any:
        raise ConnectionError("down")

    async def ping(self) -> Any:
        raise ConnectionError("down")


def test_a_redis_outage_reads_as_a_miss() -> None:
    cache = RedisCache(BrokenRedis(), ttl_seconds=60)

    async def go() -> tuple[Any, bool]:
        await cache.set("k", {"a": 1})
        await cache.delete("k")
        return await cache.get("k"), await cache.ping()

    assert asyncio.run(go()) == (None, False)


def test_history_is_503_without_a_database(fake_client: FakeSandboxClient) -> None:
    with make_client(FakeSessions(), fake_client) as client:
        assert client.get("/v1/chats").status_code == 503
        assert client.get("/ready").json()["ready"] is True
        storage = client.get("/v1/info").json()["storage"]
    assert storage["postgres"]["ok"] is None
    assert storage["redis"]["ok"] is None
    assert isinstance(NullCache(), NullCache)
