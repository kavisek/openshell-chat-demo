"""The Deep Agents adapter: LangChain's `create_deep_agent`, which adds planning
(`write_todos`), a virtual filesystem, and subagents (`task`) to a LangGraph loop."""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any

from agent.events import RunTracker, usage_from_langchain
from agent.harness.base import Emit, HarnessId, Turn
from agent.harness.drivers import CrusoeModel, SandboxShell, clip, package_version
from agent.harness.prompts import (
    DEEPAGENTS_NOTE,
    SHELL_DOC,
    SYSTEM_PROMPT,
    TOOLS,
    WEB_SEARCH_DOC,
)

# Builds the agent graph: (model, tools, system_prompt, max_steps) -> graph.
AgentFactory = Callable[[Any, list[Any], str, int], Any]

# Keys LangGraph injects into a tool's input that aren't the model's arguments.
_INJECTED = {"runtime", "state", "config", "tool_call_id", "store"}


def create_agent(model: Any, tools: list[Any], system_prompt: str, max_steps: int) -> Any:
    from deepagents import create_deep_agent
    from langchain.agents.middleware import ModelCallLimitMiddleware

    return create_deep_agent(
        model=model, tools=tools, system_prompt=system_prompt,
        middleware=[ModelCallLimitMiddleware(run_limit=max_steps, exit_behavior="end")],
    )


@lru_cache(maxsize=1)
def builtin_tools() -> list[str]:
    """The tools create_deep_agent adds on its own: planning, files, and subagents. Read
    from a graph built with a stand-in model, so the list matches the installed version."""
    try:
        from langchain_core.language_models.fake_chat_models import FakeListChatModel

        graph = create_agent(FakeListChatModel(responses=[""]), [], "", 1)
        return sorted(graph.nodes["tools"].bound.tools_by_name)
    except Exception:
        return []


def text_of(content: Any) -> str:
    """The text of a LangChain message's content, which may be a list of blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content
                       if not isinstance(b, dict) or b.get("type") in (None, "text"))
    return ""


class DeepAgentsHarness:
    id: HarnessId = "deepagents"

    def __init__(self, model: CrusoeModel, shell: SandboxShell,
                 create: AgentFactory = create_agent) -> None:
        self._model = model
        self._shell = shell
        self._create = create

    def describe(self) -> dict[str, Any]:
        builtins = [{"name": n, "description": "Built into Deep Agents."}
                    for n in builtin_tools()]
        return {"id": self.id, "name": "Deep Agents", "agent": "create_deep_agent",
                "version": package_version("deepagents"), "max_steps": "param",
                "tools": TOOLS + builtins}

    def _tools(self, chat_id: str) -> list[Any]:
        from langchain_core.tools import StructuredTool

        async def shell(command: str) -> str:
            return await self._shell.run(chat_id, command)

        async def web_search(query: str) -> str:
            return await self._shell.web_search(chat_id, query)

        return [
            StructuredTool.from_function(coroutine=shell, name="shell", description=SHELL_DOC),
            StructuredTool.from_function(coroutine=web_search, name="web_search",
                                         description=WEB_SEARCH_DOC),
        ]

    async def run(self, turn: Turn, tracker: RunTracker, emit: Emit) -> str:
        model_name = self._model.model_name
        agent = self._create(self._model.langchain(turn.params), self._tools(turn.chat_id),
                             SYSTEM_PROMPT + DEEPAGENTS_NOTE, turn.params.max_steps)
        calls: dict[str, int] = {}
        answer = ""
        state: Any = {"messages": turn.messages}
        async for ev in agent.astream_events(state, {"recursion_limit": 200}, version="v2"):
            kind, run_id, data = ev["event"], ev["run_id"], ev.get("data", {})
            if kind == "on_chat_model_start":
                calls[run_id], event = tracker.llm_start(model_name)
                emit(event)
            elif kind == "on_chat_model_stream":
                chunk, call = data.get("chunk"), calls.get(run_id, tracker.llm_calls)
                thinking = getattr(chunk, "additional_kwargs", {}).get("reasoning_content")
                if thinking:
                    emit({"type": "thinking", "call": call, "delta": thinking})
                if text := text_of(getattr(chunk, "content", "")):
                    emit({"type": "token", "call": call, "delta": text})
            elif kind == "on_chat_model_end":
                output = data.get("output")
                tool_calls = [{"name": tc.get("name"), "args": tc.get("args")}
                              for tc in getattr(output, "tool_calls", None) or []]
                emit(tracker.llm_end(calls.pop(run_id, tracker.llm_calls), model_name,
                                     usage_from_langchain(getattr(output, "usage_metadata", None)),
                                     tool_calls))
                if not tool_calls and (text := text_of(getattr(output, "content", ""))):
                    answer = text
            elif kind == "on_tool_start":
                raw = data.get("input")
                args = ({k: v for k, v in raw.items() if k not in _INJECTED}
                        if isinstance(raw, dict) else raw)
                emit(tracker.tool_start(run_id, ev.get("name", "tool"), args))
            elif kind == "on_tool_end":
                output = data.get("output")
                text = output if isinstance(output, str) else text_of(
                    getattr(output, "content", output))
                emit(tracker.tool_end(run_id, ev.get("name", "tool"),
                                      clip(text, self._shell.max_output_chars)))
        return answer
