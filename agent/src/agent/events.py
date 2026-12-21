"""Turns each harness's run into the events the chat UI streams.

The UI needs four things from a run: the answer as it streams, the model's thinking,
each tool call and its output, and the token usage of every LLM call. `RunTracker`
builds those events and keeps the run's totals. Each harness feeds it from its own
event stream: `StepTranslator` from NAT intermediate steps, and the Deep Agents and
Google ADK adapters in `agent.harness` from LangGraph and ADK events.
"""

from __future__ import annotations

import ast
import time
from collections.abc import Callable
from typing import Any

from nat.data_models.intermediate_step import IntermediateStep, IntermediateStepType

Event = dict[str, Any]

USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "cached_tokens", "reasoning_tokens",
                "total_tokens")


def _tool_input(value: Any) -> Any:
    # TOOL_START carries the arguments as the repr of a dict, such as "{'command': 'ls'}".
    if isinstance(value, str):
        try:
            return ast.literal_eval(value)
        except (ValueError, SyntaxError):
            return value
    return value


def _tool_output(value: Any) -> str:
    # TOOL_END carries a LangChain ToolMessage; its content is the tool's return value.
    content = getattr(value, "content", value)
    return content if isinstance(content, str) else str(content)


def _message(step: IntermediateStep) -> Any:
    metadata = step.payload.metadata
    responses = getattr(metadata, "chat_responses", None) or []
    return getattr(responses[0], "message", None) if responses else None


def usage_from_langchain(metadata: Any) -> dict[str, int]:
    """Token usage from a LangChain message's `usage_metadata`."""
    m = metadata or {}
    return {
        "prompt_tokens": int(m.get("input_tokens") or 0),
        "completion_tokens": int(m.get("output_tokens") or 0),
        "cached_tokens": int((m.get("input_token_details") or {}).get("cache_read") or 0),
        "reasoning_tokens": int((m.get("output_token_details") or {}).get("reasoning") or 0),
        "total_tokens": int(m.get("total_tokens") or 0),
    }


def usage_from_adk(metadata: Any) -> dict[str, int]:
    """Token usage from an ADK event's `usage_metadata`.

    LiteLLM maps the OpenAI `completion_tokens`, which include reasoning tokens, to
    `candidates_token_count`, so the fields line up with the other harnesses.
    """
    prompt = int(getattr(metadata, "prompt_token_count", 0) or 0)
    completion = int(getattr(metadata, "candidates_token_count", 0) or 0)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cached_tokens": int(getattr(metadata, "cached_content_token_count", 0) or 0),
        "reasoning_tokens": int(getattr(metadata, "thoughts_token_count", 0) or 0),
        "total_tokens": prompt + completion,
    }


class RunTracker:
    """Builds the events of one run and keeps its totals. Not shared across runs."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        # Inject a fake clock in tests to get deterministic durations.
        self._clock = clock
        self._started = clock()
        self._call_started: dict[int, float] = {}
        self._tool_started: dict[str, float] = {}
        self.totals: dict[str, int] = dict.fromkeys(USAGE_FIELDS, 0)
        self.llm_calls = 0
        self.tool_calls = 0

    def elapsed_ms(self) -> int:
        return round((self._clock() - self._started) * 1000)

    def llm_start(self, model: str) -> tuple[int, Event]:
        self.llm_calls += 1
        self._call_started[self.llm_calls] = self._clock()
        return self.llm_calls, {"type": "llm_start", "call": self.llm_calls, "model": model,
                                "t_ms": self.elapsed_ms()}

    def llm_end(self, call: int, model: str, usage: dict[str, int],
                tool_calls: list[dict[str, Any]]) -> Event:
        usage = {k: int(usage.get(k) or 0) for k in USAGE_FIELDS}
        for k, v in usage.items():
            self.totals[k] += v
        started = self._call_started.pop(call, self._clock())
        return {"type": "llm_end", "call": call, "model": model, "usage": usage,
                "duration_ms": round((self._clock() - started) * 1000),
                "tool_calls": tool_calls, "t_ms": self.elapsed_ms()}

    def tool_start(self, tool_id: str, name: str, tool_input: Any) -> Event:
        self.tool_calls += 1
        self._tool_started[tool_id] = self._clock()
        return {"type": "tool_start", "id": tool_id, "name": name, "input": tool_input,
                "t_ms": self.elapsed_ms()}

    def tool_end(self, tool_id: str, name: str, output: str) -> Event:
        started = self._tool_started.pop(tool_id, self._clock())
        return {"type": "tool_end", "id": tool_id, "name": name, "output": output,
                "duration_ms": round((self._clock() - started) * 1000),
                "t_ms": self.elapsed_ms()}

    def summary(self) -> Event:
        return {"usage": dict(self.totals), "llm_calls": self.llm_calls,
                "tool_calls": self.tool_calls, "duration_ms": self.elapsed_ms()}


class StepTranslator:
    """Translates the NAT intermediate steps of one workflow run into a tracker's
    events."""

    def __init__(self, tracker: RunTracker | None = None) -> None:
        self.tracker = tracker or RunTracker()
        self._calls: dict[str, int] = {}

    def translate(self, step: IntermediateStep) -> list[Event]:
        p = step.payload
        kind = p.event_type

        if kind == IntermediateStepType.LLM_START:
            call, event = self.tracker.llm_start(p.name or "")
            self._calls[p.UUID] = call
            return [event]

        if kind == IntermediateStepType.LLM_NEW_TOKEN:
            call = self._calls.get(p.UUID, self.tracker.llm_calls)
            events: list[Event] = []
            message = _message(step)
            thinking = getattr(message, "additional_kwargs", {}).get("reasoning_content")
            if thinking:
                events.append({"type": "thinking", "call": call, "delta": thinking})
            chunk = p.data.chunk if p.data else None
            if isinstance(chunk, str) and chunk:
                events.append({"type": "token", "call": call, "delta": chunk})
            return events

        if kind == IntermediateStepType.LLM_END:
            call = self._calls.get(p.UUID, self.tracker.llm_calls)
            usage = p.usage_info.token_usage.model_dump() if p.usage_info else {}
            message = _message(step)
            tool_calls = [{"name": tc.get("name"), "args": tc.get("args")}
                          for tc in getattr(message, "tool_calls", None) or []]
            return [self.tracker.llm_end(call, p.name or "", usage, tool_calls)]

        if kind == IntermediateStepType.TOOL_START:
            return [self.tracker.tool_start(p.UUID, p.name or "",
                                    _tool_input(p.data.input if p.data else None))]

        if kind == IntermediateStepType.TOOL_END:
            return [self.tracker.tool_end(p.UUID, p.name or "",
                                  _tool_output(p.data.output if p.data else ""))]

        return []
