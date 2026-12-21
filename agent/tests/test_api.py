from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from nat.data_models.intermediate_step import IntermediateStep, IntermediateStepType
from pydantic import SecretStr

from agent import main
from agent.main import create_app
from agent.sandboxes import SandboxManager
from tests.conftest import FakeSandboxClient, llm_end_step, step, token_step, tool_steps

SCRIPT = [
    step(IntermediateStepType.LLM_START, name="gemma"),
    token_step(thinking="I should run nproc."),
    llm_end_step(200, 40, [{"name": "shell", "args": {"command": "nproc"}}]),
    *tool_steps("nproc", "exit_code: 0\nstdout:\n4"),
    step(IntermediateStepType.LLM_START, "llm-2", name="gemma"),
    token_step(content="The sandbox has 4 CPUs.", uuid="llm-2"),
    llm_end_step(260, 12, uuid="llm-2"),
]


class FakeSessions:
    """Mimics NAT's SessionManager: replays SCRIPT as intermediate steps."""

    def __init__(self, fail: bool = False, llm: Any = None) -> None:
        self.config = SimpleNamespace(
            llms={"model": llm or SimpleNamespace(type="ollama", model_name="gemma4:e4b-mlx",
                                                  base_url="http://ollama.invalid")},
            workflow=SimpleNamespace(llm_name="model"))
        self.fail = fail
        self.conversation_ids: list[str | None] = []
        self.requests: list[Any] = []

    @asynccontextmanager
    async def session(self, conversation_id: str | None = None) -> AsyncIterator[Any]:
        self.conversation_ids.append(conversation_id)
        yield self

    @asynccontextmanager
    async def run(self, request: Any) -> AsyncIterator[Any]:
        self.requests.append(request)
        subscribers: list[Callable[[IntermediateStep], None]] = []
        fail = self.fail

        async def result(to_type: type | None = None) -> str:
            for s in SCRIPT:
                for fn in subscribers:
                    fn(s)
            if fail:
                raise RuntimeError("model went away")
            return "The sandbox has 4 CPUs."

        manager = SimpleNamespace(subscribe=subscribers.append)
        yield SimpleNamespace(context=SimpleNamespace(intermediate_step_manager=manager),
                              result=result)


def make_client(sessions: FakeSessions, fake: FakeSandboxClient) -> TestClient:
    @asynccontextmanager
    async def load(_path: Path) -> AsyncIterator[FakeSessions]:
        yield sessions

    manager = SandboxManager(fake, "default")
    return TestClient(create_app(load=load, manager=lambda: manager))


@pytest.fixture
def sessions() -> FakeSessions:
    return FakeSessions()


@pytest.fixture
def client(sessions: FakeSessions, fake_client: FakeSandboxClient) -> Iterator[TestClient]:
    with make_client(sessions, fake_client) as c:
        yield c


def events(client: TestClient, body: dict[str, Any]) -> list[dict[str, Any]]:
    with client.stream("POST", "/v1/chat", json=body) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        return [json.loads(line[6:]) for line in response.iter_lines()
                if line.startswith("data: ")]


BODY = {"chat_id": "abc123", "messages": [{"role": "user", "content": "How many CPUs?"}]}


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_chat_streams_thinking_tools_usage_and_final(client: TestClient,
                                                      sessions: FakeSessions) -> None:
    got = events(client, BODY)
    types = [e["type"] for e in got]
    assert types == ["run_start", "llm_start", "thinking", "llm_end", "tool_start", "tool_end",
                     "llm_start", "token", "llm_end", "final"]
    final = got[-1]
    assert final["content"] == "The sandbox has 4 CPUs."
    assert final["usage"]["prompt_tokens"] == 460
    assert final["usage"]["completion_tokens"] == 52
    assert (final["llm_calls"], final["tool_calls"]) == (2, 1)
    # The chat ID becomes NAT's conversation ID, which picks the sandbox.
    assert sessions.conversation_ids == ["abc123"]
    assert sessions.requests[0].messages[0].content == "How many CPUs?"


def test_chat_reports_errors_with_partial_usage(fake_client: FakeSandboxClient) -> None:
    with make_client(FakeSessions(fail=True), fake_client) as c:
        got = events(c, BODY)
    assert got[-1]["type"] == "error"
    assert "model went away" in got[-1]["detail"]
    assert got[-1]["usage"]["total_tokens"] == 512


@pytest.mark.parametrize("body", [
    {"chat_id": "abc", "messages": []},
    {"chat_id": "../etc", "messages": [{"role": "user", "content": "hi"}]},
    {"chat_id": "abc", "messages": [{"role": "tool", "content": "hi"}]},
])
def test_chat_rejects_bad_requests(client: TestClient, body: dict[str, Any]) -> None:
    assert client.post("/v1/chat", json=body).status_code == 422


def test_sandbox_status_and_delete(client: TestClient, fake_client: FakeSandboxClient) -> None:
    assert client.get("/v1/chats/abc123/sandbox").status_code == 404
    fake_client.sandboxes["chat-abc123"] = []
    assert client.get("/v1/chats/abc123/sandbox").json()["phase"] == "ready"
    assert client.delete("/v1/chats/abc123/sandbox").status_code == 204
    assert "chat-abc123" not in fake_client.sandboxes


def test_info_reports_model_and_gateway(client: TestClient) -> None:
    body = client.get("/v1/info").json()
    assert body["model"] == "gemma4:e4b-mlx"
    assert body["openshell"] == {"endpoint": "127.0.0.1:9004", "workspace": "default",
                                 "ok": True, "version": "test"}
    assert body["llm"]["provider"] == "ollama"
    assert body["llm"]["ok"] is False


def crusoe_llm(key: str) -> Any:
    return SimpleNamespace(type="crusoe", model_name="deepseek-ai/DeepSeek-V4.1-Flash",
                           base_url="https://crusoe.invalid/v1", api_key=SecretStr(key))


def test_info_reports_crusoe_pricing(fake_client: FakeSandboxClient,
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, str]] = []

    async def fake_pricing(base_url: str, api_key: str, model: str) -> dict[str, str]:
        calls.append((base_url, api_key, model))
        return {"prompt": "0.29", "completion": "1.20", "input_cache_reads": "0.007"}

    monkeypatch.setattr(main, "model_pricing", fake_pricing)
    monkeypatch.setattr(main, "_pricing_cache", {})
    with make_client(FakeSessions(llm=crusoe_llm("k")), fake_client) as c:
        first = c.get("/v1/info").json()["llm"]
        c.get("/v1/info")
    assert first["ok"] is True
    assert first["pricing"]["completion"] == "1.20"
    assert first["pricing_unit"] == "USD per 1M tokens"
    assert calls == [("https://crusoe.invalid/v1", "k", "deepseek-ai/DeepSeek-V4.1-Flash")]


def test_info_flags_a_missing_crusoe_key(fake_client: FakeSandboxClient) -> None:
    with make_client(FakeSessions(llm=crusoe_llm("")), fake_client) as c:
        llm = c.get("/v1/info").json()["llm"]
    assert llm == {"provider": "crusoe", "url": "https://crusoe.invalid/v1", "ok": False,
                   "detail": "CRUSOE_API_KEY is not set"}
