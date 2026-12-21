"""Chat history against a real Postgres in a container, migrated by Alembic.

Run with `uv run pytest -m integration`. Docker must be running.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from pydantic import SecretStr

import agent.chats.models  # noqa: F401
from agent.chats import service
from agent.chats.schemas import ChatDoc
from agent.config import Settings
from agent.db import Base, make_engine
from agent.main import create_app
from agent.sandboxes import SandboxManager
from tests.conftest import FakeSandboxClient
from tests.test_api import FakeSessions

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    testcontainers = pytest.importorskip("testcontainers.postgres")
    try:
        container = testcontainers.PostgresContainer("postgres:17-alpine", driver="asyncpg")
        container.start()
    except Exception as error:  # Docker isn't running.
        pytest.skip(f"Postgres container unavailable: {type(error).__name__}")
    try:
        url = container.get_connection_url()
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")
        yield url
    finally:
        container.stop()


def a_chat(chat_id: str = "c1", *, title: str = "Is 221 prime?", turns: int = 1,
           updated_at: int = 2_000) -> ChatDoc:
    """A chat with two panels, the right one a turn behind."""
    def messages(n: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for i in range(n):
            out.append({"id": f"u{i}", "role": "user", "content": "Is 221 prime?",
                        "createdAt": 1_000 + i})
            out.append({"id": f"a{i}", "role": "assistant", "content": "No, 13 x 17.",
                        "createdAt": 1_001 + i,
                        "trace": {"status": "done", "usage": {"total_tokens": 1200}}})
        return out

    params = {"temperature": 0.2, "max_tokens": None, "thinking": True, "max_steps": 8}
    return ChatDoc.model_validate({
        "id": chat_id, "title": title, "createdAt": 1_000, "updatedAt": updated_at,
        "panels": [
            {"id": f"{chat_id}l", "harness": "deepagents", "params": params,
             "messages": messages(turns)},
            {"id": f"{chat_id}r", "harness": "adk", "params": params,
             "messages": messages(max(turns - 1, 0))},
        ]})


def run(url: str, fn: Any) -> Any:
    """Runs `fn(session)` in a fresh session, then truncates every table."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker

    async def go() -> Any:
        engine = make_engine(url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as session:
                return await fn(session)
        finally:
            async with engine.begin() as conn:
                await conn.execute(text("TRUNCATE chats CASCADE"))
            await engine.dispose()

    return asyncio.run(go())


def test_models_match_the_migrations(database_url: str) -> None:
    async def diff() -> list[Any]:
        engine = make_engine(database_url)
        async with engine.connect() as conn:
            changes = await conn.run_sync(
                lambda c: compare_metadata(MigrationContext.configure(c), Base.metadata))
        await engine.dispose()
        return list(changes)

    assert asyncio.run(diff()) == []


def test_a_saved_chat_reads_back_unchanged(database_url: str) -> None:
    chat = a_chat(turns=2)

    async def go(session: Any) -> ChatDoc:
        assert await service.save_chat(session, chat) is True
        return await service.get_chat(session, "c1")

    assert run(database_url, go) == chat


def test_saving_again_replaces_the_chat(database_url: str) -> None:
    async def go(session: Any) -> ChatDoc:
        await service.save_chat(session, a_chat(turns=2))
        assert await service.save_chat(session, a_chat(turns=1, title="Renamed")) is False
        return await service.get_chat(session, "c1")

    got = run(database_url, go)
    assert got.title == "Renamed"
    assert [len(p.messages) for p in got.panels] == [2, 0]


def test_the_list_is_newest_first_with_turn_counts(database_url: str) -> None:
    async def go(session: Any) -> list[Any]:
        await service.save_chat(session, a_chat("old", turns=3, updated_at=1_000))
        await service.save_chat(session, a_chat("new", turns=1, updated_at=9_000))
        return await service.list_chats(session, 10, 0)

    got = run(database_url, go)
    assert [(c.id, c.turns, c.harnesses) for c in got] == [
        ("new", 1, ["deepagents", "adk"]), ("old", 3, ["deepagents", "adk"])]


def test_deleting_removes_panels_and_messages(database_url: str) -> None:
    async def go(session: Any) -> None:
        await service.save_chat(session, a_chat())
        await service.delete_chat(session, "c1")
        with pytest.raises(service.ChatNotFound):
            await service.get_chat(session, "c1")
        with pytest.raises(service.ChatNotFound):
            await service.delete_chat(session, "c1")

    run(database_url, go)


class FakeCache:
    """An in-memory cache that records what the router does with it."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.hits = 0

    async def get(self, key: str) -> Any:
        if key in self.data:
            self.hits += 1
        return self.data.get(key)

    async def set(self, key: str, value: Any) -> None:
        self.data[key] = value

    async def delete(self, *keys: str) -> None:
        for k in keys:
            self.data.pop(k, None)

    async def ping(self) -> bool:
        return True


@pytest.fixture
def api(database_url: str,
        fake_client: FakeSandboxClient) -> Iterator[tuple[TestClient, FakeCache]]:
    from agent.cache import get_cache

    @asynccontextmanager
    async def load(_path: Path) -> AsyncIterator[FakeSessions]:
        yield FakeSessions()

    manager = SandboxManager(fake_client, "default")
    config = Settings(database_url=SecretStr(database_url))
    app = create_app(load=load, manager=lambda: manager, config=config)
    cache = FakeCache()
    app.dependency_overrides[get_cache] = lambda: cache
    with TestClient(app) as client:
        yield client, cache
        client.delete("/v1/chats/c1")


def test_the_api_caches_reads_and_invalidates_on_write(api: tuple[TestClient, FakeCache]) -> None:
    client, cache = api
    body = a_chat().model_dump(by_alias=True)
    assert client.put("/v1/chats/c1", json=body).status_code == 201
    assert client.put("/v1/chats/c1", json=body).status_code == 200
    assert client.get("/v1/chats/c1").json() == body
    assert client.get("/v1/chats/c1").json() == body
    assert cache.hits == 1
    assert client.get("/v1/chats").json()["items"][0]["id"] == "c1"
    body["title"] = "Renamed"
    client.put("/v1/chats/c1", json=body)
    assert client.get("/v1/chats/c1").json()["title"] == "Renamed"
    assert client.get("/v1/chats").json()["items"][0]["title"] == "Renamed"


def test_the_api_reports_errors(api: tuple[TestClient, FakeCache]) -> None:
    client, _ = api
    body = a_chat().model_dump(by_alias=True)
    assert client.get("/v1/chats/nope").status_code == 404
    assert client.get("/v1/chats/" + "a" * 20).status_code == 422
    assert client.put("/v1/chats/other", json=body).status_code == 422
    client.put("/v1/chats/c1", json=body)
    stolen = a_chat("c2").model_dump(by_alias=True)
    stolen["panels"][0]["id"] = "c1l"
    assert client.put("/v1/chats/c2", json=stolen).status_code == 409
    assert client.get("/ready").json()["storage"]["postgres"]["ok"] is True
