"""The Strands Agents adapter: a Strands `Agent` with its OpenAI-compatible model
provider pointed at Crusoe.

Strands' OpenAI provider doesn't pass on DeepSeek's `reasoning_content`, so this
harness shows no thinking, even with thinking on.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from agent.events import RunTracker
from agent.harness.base import Emit, HarnessId, Turn
from agent.harness.drivers import CrusoeModel, SandboxShell, clip, package_version
from agent.harness.prompts import SHELL_DOC, SYSTEM_PROMPT, TOOLS, WEB_SEARCH_DOC

# Runs a turn: (agent, prompt) -> Strands stream events.
RunFn = Callable[[Any, str], AsyncIterator[dict[str, Any]]]


def run_agent(agent: Any, prompt: str) -> AsyncIterator[dict[str, Any]]:
    events: AsyncIterator[dict[str, Any]] = agent.stream_async(prompt)
    return events


def usage_from_strands(usage: dict[str, Any] | None) -> dict[str, int]:
    """Token usage from a Strands `metadata` event, in the other harnesses' fields."""
    usage = usage or {}
    prompt = int(usage.get("inputTokens", 0) or 0)
    completion = int(usage.get("outputTokens", 0) or 0)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cached_tokens": int(usage.get("cacheReadInputTokens", 0) or 0),
        "reasoning_tokens": 0,
        "total_tokens": prompt + completion,
    }


def _text(content: list[dict[str, Any]]) -> str:
    return "".join(block.get("text", "") for block in content if isinstance(block, dict))


class StrandsHarness:
    id: HarnessId = "strands"

    def __init__(self, model: CrusoeModel, shell: SandboxShell,
                 run: RunFn = run_agent) -> None:
        self._model = model
        self._shell = shell
        self._run = run

    def describe(self) -> dict[str, Any]:
        return {"id": self.id, "name": "Strands Agents", "agent": "Agent",
                "version": package_version("strands-agents"), "max_steps": "param",
                "tools": TOOLS}

    def _agent(self, turn: Turn) -> Any:
        from strands import Agent, tool

        @tool(name="shell", description=SHELL_DOC)
        async def shell(command: str) -> str:
            return await self._shell.run(turn.chat_id, command)

        @tool(name="web_search", description=WEB_SEARCH_DOC)
        async def web_search(query: str) -> str:
            return await self._shell.web_search(turn.chat_id, query)

        # Strands keeps the conversation on the agent. The UI sends all of it each turn,
        # so start a fresh agent with the earlier turns as its history.
        history: list[Any] = [{"role": m["role"], "content": [{"text": m["content"]}]}
                              for m in turn.messages[:-1]]
        return Agent(model=self._model.strands(turn.params), tools=[shell, web_search],
                     system_prompt=SYSTEM_PROMPT, messages=history, callback_handler=None)

    async def run(self, turn: Turn, tracker: RunTracker, emit: Emit) -> str:
        model_name = self._model.model_name
        call: int | None = None
        usage: dict[str, Any] | None = None
        names: dict[str, str] = {}  # Tool use ID -> tool name, for the tool's end event.
        answer = ""
        async for ev in self._run(self._agent(turn), turn.messages[-1]["content"]):
            raw = ev.get("event", {})
            if "messageStart" in raw:
                if tracker.llm_calls >= turn.params.max_steps:
                    break  # The step limit: stop before another model call.
                call, event = tracker.llm_start(model_name)
                usage = None
                emit(event)
            elif "metadata" in raw:
                usage = raw["metadata"].get("usage")
            elif "data" in ev and call is not None:
                emit({"type": "token", "call": call, "delta": ev["data"]})
            elif "reasoningText" in ev and call is not None:
                emit({"type": "thinking", "call": call, "delta": ev["reasoningText"]})
            elif "message" in ev:
                message = ev["message"]
                content = message.get("content", [])
                if message.get("role") == "assistant" and call is not None:
                    uses = [b["toolUse"] for b in content if "toolUse" in b]
                    emit(tracker.llm_end(call, model_name, usage_from_strands(usage),
                                         [{"name": u["name"], "args": u.get("input") or {}}
                                          for u in uses]))
                    call = None
                    for u in uses:
                        names[u["toolUseId"]] = u["name"]
                        emit(tracker.tool_start(u["toolUseId"], u["name"], u.get("input") or {}))
                    if not uses:
                        answer = _text(content) or answer
                else:
                    for block in content:
                        if result := block.get("toolResult"):
                            text = _text(result.get("content", []))
                            emit(tracker.tool_end(result["toolUseId"],
                                                  names.get(result["toolUseId"], "tool"),
                                                  clip(text, self._shell.max_output_chars)))
            elif "result" in ev:
                answer = str(ev["result"]).strip() or answer
        return answer
