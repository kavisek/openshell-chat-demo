"""The orchestrator: holds the harness adapters and owns one turn's lifecycle."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any

from agent.config import Settings
from agent.events import Event, RunTracker
from agent.harness.adk import AdkHarness
from agent.harness.base import Harness, Turn
from agent.harness.deep_agents import DeepAgentsHarness
from agent.harness.drivers import CrusoeModel, SandboxShell
from agent.harness.nat import NatHarness
from agent.harness.strands import StrandsHarness
from agent.sandboxes import SandboxManager

# Harness errors that mean the run hit its step limit, by class name: Google ADK raises
# LlmCallsLimitExceededError.
_STEP_LIMIT_ERRORS = {"LlmCallsLimitExceededError"}


def step_limit_detail(max_steps: int) -> str:
    return (f"Stopped at the step limit ({max_steps} LLM calls) before the model answered. "
            "Raise Steps in the panel's settings, or ask a narrower question.")


class HarnessRunner:
    """Streams one turn of any harness as events, ending with `final` or `error`.

    It has no harness logic of its own. It picks the adapter, gives it a fresh
    tracker, relays its events, and makes sure the run stops when the client goes
    away."""

    def __init__(self, harnesses: Iterable[Harness],
                 tracker: Callable[[], RunTracker] = RunTracker) -> None:
        self._harnesses: dict[str, Harness] = {h.id: h for h in harnesses}
        self._tracker = tracker

    def describe(self) -> list[dict[str, Any]]:
        return [h.describe() for h in self._harnesses.values()]

    def __contains__(self, harness_id: str) -> bool:
        return harness_id in self._harnesses

    async def stream(self, harness_id: str, turn: Turn,
                     start: dict[str, Any] | None = None) -> AsyncIterator[Event]:
        harness = self._harnesses[harness_id]
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Event | None] = asyncio.Queue()
        tracker = self._tracker()

        def emit(event: Event) -> None:
            # Frameworks can emit from callback threads, so hop onto the loop.
            loop.call_soon_threadsafe(queue.put_nowait, event)

        async def work() -> None:
            try:
                answer = await harness.run(turn, tracker, emit)
                if not answer.strip() and tracker.llm_calls >= turn.params.max_steps:
                    # Some harnesses end quietly at the limit, with no answer.
                    emit({"type": "error", "detail": step_limit_detail(turn.params.max_steps),
                          **tracker.summary()})
                else:
                    emit({"type": "final", "content": answer, **tracker.summary()})
            except Exception as error:
                detail = (step_limit_detail(turn.params.max_steps)
                          if type(error).__name__ in _STEP_LIMIT_ERRORS
                          else f"{type(error).__name__}: {error}")
                emit({"type": "error", "detail": detail, **tracker.summary()})
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        task = asyncio.create_task(work())
        try:
            yield {"type": "run_start", "run_id": uuid.uuid4().hex, "chat_id": turn.chat_id,
                   "harness": harness_id, "params": turn.params.model_dump(), **(start or {})}
            while (event := await queue.get()) is not None:
                yield event
        finally:
            # Deterministic cleanup: a closed stream cancels the run.
            if not task.done():
                task.cancel()


def build_runner(sessions: Any, llm: Any, manager: Callable[[], SandboxManager],
                 settings: Settings) -> HarnessRunner:
    """The composition root: wires the real drivers into every adapter."""
    shell = SandboxShell(manager, settings.shell_timeout_seconds,
                         settings.shell_max_output_chars)
    harnesses: list[Harness] = [NatHarness(sessions)]
    if getattr(llm, "type", None) == "crusoe":
        model = CrusoeModel.from_nat(llm)
        harnesses += [DeepAgentsHarness(model, shell), AdkHarness(model, shell),
                      StrandsHarness(model, shell)]
    return HarnessRunner(harnesses)
