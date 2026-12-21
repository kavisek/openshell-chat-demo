"""Health checks for the chat history stores."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from agent.cache import Cache, NullCache


async def storage_status(engine: Any, cache: Cache) -> dict[str, Any]:
    """Each store's state: ok true or false, or None when it isn't configured."""
    postgres: dict[str, Any] = {"ok": None, "detail": "DATABASE_URL is not set"}
    if engine is not None:
        try:
            async with engine.connect() as conn:
                version = await conn.scalar(text("SHOW server_version"))
            postgres = {"ok": True, "version": version}
        except Exception as error:
            postgres = {"ok": False, "detail": type(error).__name__}
    if isinstance(cache, NullCache):
        redis: dict[str, Any] = {"ok": None, "detail": "REDIS_URL is not set"}
    else:
        redis = {"ok": await cache.ping()}
    return {"postgres": postgres, "redis": redis}
