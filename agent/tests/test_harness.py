"""Tests for the harness adapters and the orchestrator.

Each adapter runs against fakes: the in-memory sandbox client, and a scripted stand-in
for its framework's event stream. The real `shell` tool runs, so the tests also check
that a tool call lands in the panel's own sandbox.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from agent.crusoe import THINKING, apply_params
from agent.events import RunTracker, usage_from_adk, usage_from_langchain
from agent.harness import HarnessRunner, Turn
from agent.harness.adk import AdkHarness
from agent.harness.deep_agents import DeepAgentsHarness
from agent.harness.drivers import SandboxShell, wikipedia_command
from agent.harness.strands import StrandsHarness
from tests.conftest import FakeSandboxClient, Recorder, a_model, a_turn

# --- Deep Agents --------------------------------------------------------------------


class ScriptedGraph:
    """Stands in for a compiled Deep Agents graph. It streams LangGraph v2 events for
    one tool call and an answer, and runs the real tool it was given."""

    def __init__(self, tools: list[Any]) -> None:
        self.tools = tools

    async def astream_events(self, state: Any, config: Any, version: str
                             ) -> AsyncIterator[dict[str, Any]]:
        call = SimpleNamespace(tool_calls=[{"name": "shell", "args": {"command": "factor 221"}}],
                               usage_metadata={"input_tokens": 3000, "output_tokens": 40,
                                               "total_tokens": 3040}, content="")
        yield {"event": "on_chat_model_start", "run_id": "m1"}
        yield {"event": "on_chat_model_stream", "run_id": "m1",
               "data": {"chunk": SimpleNamespace(content="", additional_kwargs={
                   "reasoning_content": "Use factor."})}}
        yield {"event": "on_chat_model_end", "run_id": "m1", "data": {"output": call}}
        yield {"event": "on_tool_start", "run_id": "t1", "name": "shell",
               "data": {"input": {"command": "factor 221", "runtime": object()}}}
        output = await self.tools[0].ainvoke({"command": "factor 221"})
        yield {"event": "on_tool_end", "run_id": "t1", "name": "shell",
               "data": {"output": output}}
        answer = SimpleNamespace(tool_calls=[], content="221 = 13 x 17, so it isn't prime.",
                                 usage_metadata={"input_tokens": 3100, "output_tokens": 20,
                                                 "total_tokens": 3120,
                                                 "input_token_details": {"cache_read": 3000}})
        yield {"event": "on_chat_model_start", "run_id": "m2"}
        yield {"event": "on_chat_model_stream", "run_id": "m2",
               "data": {"chunk": SimpleNamespace(content="221 = 13 x 17", additional_kwargs={})}}
        yield {"event": "on_chat_model_end", "run_id": "m2", "data": {"output": answer}}


def test_deep_agents_runs_the_tool_in_the_panel_sandbox(shell: SandboxShell,
                                                        fake_client: FakeSandboxClient) -> None:
    built: dict[str, Any] = {}

    def create(model: Any, tools: list[Any], prompt: str, max_steps: int) -> ScriptedGraph:
        built.update(model=model, prompt=prompt, max_steps=max_steps)
        return ScriptedGraph(tools)

    tracker, emit = RunTracker(), Recorder()
    answer = asyncio.run(DeepAgentsHarness(a_model(), shell, create).run(
        a_turn(chat_id="left1", max_steps=5, temperature=0.7), tracker, emit))

    assert answer == "221 = 13 x 17, so it isn't prime."
    assert emit.types() == ["llm_start", "thinking", "llm_end", "tool_start", "tool_end",
                            "llm_start", "token", "llm_end"]
    assert emit.of("tool_start")[0]["input"] == {"command": "factor 221"}
    assert "ran factor 221" in emit.of("tool_end")[0]["output"]
    assert fake_client.sandboxes == {"chat-left1": ["factor 221"]}
    assert (built["max_steps"], built["model"].temperature) == (5, 0.7)
    assert tracker.summary()["usage"]["cached_tokens"] == 3000


# --- Google ADK ---------------------------------------------------------------------


def adk_event(*parts: Any, partial: bool = False, usage: Any = None) -> Any:
    return SimpleNamespace(content=SimpleNamespace(parts=list(parts)), partial=partial,
                           usage_metadata=usage)


def part(text: str | None = None, thought: bool = False, function_call: Any = None,
         function_response: Any = None) -> Any:
    return SimpleNamespace(text=text, thought=thought, function_call=function_call,
                           function_response=function_response)


def test_adk_replays_history_and_runs_the_tool(shell: SandboxShell,
                                               fake_client: FakeSandboxClient) -> None:
    seen: dict[str, Any] = {}

    async def run(agent: Any, sessions: Any, session_id: str, message: Any,
                  max_llm_calls: int) -> AsyncIterator[Any]:
        session = await sessions.get_session(app_name="chat", user_id="chat",
                                             session_id=session_id)
        seen.update(history=len(session.events), max_llm_calls=max_llm_calls,
                    message=message.parts[0].text)
        call = SimpleNamespace(id="c1", name="shell", args={"command": "factor 221"})
        yield adk_event(part("Use factor.", thought=True), partial=True)
        yield adk_event(part(function_call=call),
                        usage=SimpleNamespace(prompt_token_count=500, candidates_token_count=40,
                                              thoughts_token_count=12))
        output = await agent.tools[0]("factor 221")
        yield adk_event(part(function_response=SimpleNamespace(
            id="c1", name="shell", response={"result": output})))
        yield adk_event(part("No."), partial=True)
        yield adk_event(part("No. 221 = 13 x 17."),
                        usage=SimpleNamespace(prompt_token_count=600, candidates_token_count=10))

    history = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello!"}]
    tracker, emit = RunTracker(), Recorder()
    answer = asyncio.run(AdkHarness(a_model(), shell, run).run(
        a_turn(chat_id="right1", history=history, max_steps=3), tracker, emit))

    assert answer == "No. 221 = 13 x 17."
    assert emit.types() == ["llm_start", "thinking", "llm_end", "tool_start", "tool_end",
                            "llm_start", "token", "llm_end"]
    assert seen == {"history": 2, "max_llm_calls": 3,
                    "message": "Is 221 prime? Check it in the sandbox with factor."}
    assert fake_client.sandboxes == {"chat-right1": ["factor 221"]}
    assert tracker.summary()["usage"]["reasoning_tokens"] == 12


def strands_message(role: str, *blocks: dict[str, Any]) -> dict[str, Any]:
    return {"message": {"role": role, "content": list(blocks)}}


def test_strands_replays_history_and_searches_wikipedia(
        shell: SandboxShell, fake_client: FakeSandboxClient) -> None:
    seen: dict[str, Any] = {}

    async def run(agent: Any, prompt: str) -> AsyncIterator[dict[str, Any]]:
        seen.update(history=[m["role"] for m in agent.messages], prompt=prompt,
                    tools=sorted(agent.tool_names))
        use = {"toolUseId": "t1", "name": "web_search", "input": {"query": "Kubernetes"}}
        yield {"event": {"messageStart": {"role": "assistant"}}}
        yield {"event": {"metadata": {"usage": {"inputTokens": 300, "outputTokens": 40,
                                                "cacheReadInputTokens": 128}}}}
        yield strands_message("assistant", {"toolUse": use})
        output = agent.tool.web_search(query="Kubernetes", record_direct_tool_call=False)
        yield strands_message("user", {"toolResult": {
            "toolUseId": "t1", "status": "success",
            "content": [{"text": output["content"][0]["text"]}]}})
        yield {"event": {"messageStart": {"role": "assistant"}}}
        yield {"data": "Kubernetes orchestrates containers."}
        yield {"event": {"metadata": {"usage": {"inputTokens": 500, "outputTokens": 10}}}}
        yield strands_message("assistant", {"text": "Kubernetes orchestrates containers."})
        yield {"result": "Kubernetes orchestrates containers."}

    history = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello!"}]
    tracker, emit = RunTracker(), Recorder()
    answer = asyncio.run(StrandsHarness(a_model(), shell, run).run(
        a_turn("What is Kubernetes?", chat_id="right1", history=history), tracker, emit))

    assert answer == "Kubernetes orchestrates containers."
    assert emit.types() == ["llm_start", "llm_end", "tool_start", "tool_end",
                            "llm_start", "token", "llm_end"]
    assert emit.of("tool_end")[0]["name"] == "web_search"
    assert seen == {"history": ["user", "assistant"], "prompt": "What is Kubernetes?",
                    "tools": ["shell", "web_search"]}
    # The search ran as a curl command in the chat's sandbox.
    assert fake_client.sandboxes == {"chat-right1": [wikipedia_command("Kubernetes")]}
    assert tracker.summary()["usage"]["cached_tokens"] == 128


def test_strands_stops_at_the_step_limit(shell: SandboxShell) -> None:
    async def run(agent: Any, prompt: str) -> AsyncIterator[dict[str, Any]]:
        for _ in range(5):
            yield {"event": {"messageStart": {"role": "assistant"}}}
            yield strands_message("assistant", {"text": "again"})

    tracker = RunTracker()
    asyncio.run(StrandsHarness(a_model(), shell, run).run(a_turn(max_steps=2), tracker,
                                                          Recorder()))
    assert tracker.llm_calls == 2


def test_wikipedia_command_quotes_the_query() -> None:
    command = wikipedia_command("x'; rm -rf / #")
    assert "'gsrsearch=x'\"'\"'; rm -rf / #'" in command
    assert command.startswith("curl ") and "https://en.wikipedia.org/w/api.php" in command


def test_every_harness_lists_its_tools(shell: SandboxShell) -> None:
    for harness in (AdkHarness(a_model(), shell), StrandsHarness(a_model(), shell),
                    DeepAgentsHarness(a_model(), shell)):
        names = [t["name"] for t in harness.describe()["tools"]]
        assert names[:2] == ["shell", "web_search"]


# --- Orchestrator -------------------------------------------------------------------


class FakeHarness:
    """A harness that emits one LLM call, or fails partway through."""

    id = "nat"

    def __init__(self, fail: bool = False, *, calls: int = 1, answer: str = "done",
                 error: Exception | None = None) -> None:
        self.fail = fail
        self.calls, self.answer, self.error = calls, answer, error
        self.turns: list[Turn] = []

    def describe(self) -> dict[str, Any]:
        return {"id": self.id}

    async def run(self, turn: Turn, tracker: RunTracker, emit: Any) -> str:
        self.turns.append(turn)
        for _ in range(self.calls):
            call, event = tracker.llm_start("m")
            emit(event)
            emit(tracker.llm_end(call, "m", {"prompt_tokens": 10, "completion_tokens": 2,
                                             "total_tokens": 12}, []))
        if self.fail:
            raise RuntimeError("model went away")
        if self.error:
            raise self.error
        return self.answer


def collect(runner: HarnessRunner, turn: Turn) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        return [e async for e in runner.stream("nat", turn, {"model": "m"})]
    return asyncio.run(go())


def test_runner_wraps_a_run_in_start_and_final() -> None:
    harness = FakeHarness()
    got = collect(HarnessRunner([harness]), a_turn(temperature=1.0))
    assert [e["type"] for e in got] == ["run_start", "llm_start", "llm_end", "final"]
    assert got[0]["harness"] == "nat" and got[0]["params"]["temperature"] == 1.0
    assert got[-1]["content"] == "done" and got[-1]["usage"]["total_tokens"] == 12
    assert harness.turns[0].chat_id == "abc123"


def test_runner_reports_errors_with_partial_usage() -> None:
    got = collect(HarnessRunner([FakeHarness(fail=True)]), a_turn())
    assert got[-1]["type"] == "error" and "model went away" in got[-1]["detail"]
    assert got[-1]["usage"]["total_tokens"] == 12


class LlmCallsLimitExceededError(Exception):
    """Stands in for Google ADK's error of the same name."""


def test_runner_explains_a_run_that_ends_at_the_step_limit_without_an_answer() -> None:
    got = collect(HarnessRunner([FakeHarness(calls=3, answer="")]), a_turn(max_steps=3))
    assert got[-1]["type"] == "error"
    assert got[-1]["detail"].startswith("Stopped at the step limit (3 LLM calls)")
    assert got[-1]["usage"]["total_tokens"] == 36


def test_runner_explains_adk_step_limit_errors() -> None:
    harness = FakeHarness(calls=2, error=LlmCallsLimitExceededError("limit of `2` exceeded"))
    got = collect(HarnessRunner([harness]), a_turn(max_steps=2))
    assert got[-1]["type"] == "error" and "Raise Steps" in got[-1]["detail"]


def test_runner_keeps_an_empty_answer_below_the_step_limit() -> None:
    got = collect(HarnessRunner([FakeHarness(answer="")]), a_turn(max_steps=8))
    assert got[-1] == {**got[-1], "type": "final", "content": ""}


def test_runner_lists_only_the_harnesses_it_was_given() -> None:
    runner = HarnessRunner([FakeHarness()])
    assert "nat" in runner and "adk" not in runner
    assert runner.describe() == [{"id": "nat"}]


# --- Parameters and usage -----------------------------------------------------------


@pytest.mark.parametrize(("params", "expected"), [
    ({"temperature": 0.9}, {"temperature": 0.9, "extra_body": THINKING}),
    ({"max_tokens": 64}, {"temperature": 0.2, "max_completion_tokens": 64,
                          "extra_body": THINKING}),
    ({"max_tokens": None}, {"temperature": 0.2, "extra_body": THINKING}),
    ({"thinking": False}, {"temperature": 0.2, "extra_body": None}),
])
def test_apply_params_overrides_the_request(params: Any, expected: dict[str, Any]) -> None:
    payload = {"temperature": 0.2, "max_completion_tokens": 1000, "extra_body": THINKING}
    if "max_tokens" not in params:
        expected = {"max_completion_tokens": 1000, **expected}
    assert apply_params(payload, params) == expected


def test_usage_lines_up_across_frameworks() -> None:
    lc = usage_from_langchain({"input_tokens": 100, "output_tokens": 30, "total_tokens": 130,
                               "input_token_details": {"cache_read": 64},
                               "output_token_details": {"reasoning": 10}})
    adk = usage_from_adk(SimpleNamespace(prompt_token_count=100, candidates_token_count=30,
                                         cached_content_token_count=64,
                                         thoughts_token_count=10))
    assert lc == adk == {"prompt_tokens": 100, "completion_tokens": 30, "cached_tokens": 64,
                         "reasoning_tokens": 10, "total_tokens": 130}
