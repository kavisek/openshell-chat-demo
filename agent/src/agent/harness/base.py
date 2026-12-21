"""The interface every harness adapter implements, and the data it runs on."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from agent.events import Event, RunTracker

HarnessId = Literal["nat", "deepagents", "adk", "strands"]
Emit = Callable[[Event], None]


class RunParams(BaseModel):
    """The parameters one chat panel runs with."""

    temperature: float = Field(default=0.2, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=64, le=32768,
                                   description="Cap on output tokens per LLM call.")
    thinking: bool = Field(default=True, description="Ask the model to think first.")
    max_steps: int = Field(default=8, ge=1, le=25,
                           description="Cap on LLM calls in one run. Fixed for nat.")


@dataclass(frozen=True)
class Turn:
    """One turn of one chat panel: the whole conversation so far, ending with the
    user's new message."""

    chat_id: str
    messages: list[dict[str, str]]
    params: RunParams


class Harness(Protocol):
    """An agent harness. `run` drives one turn, reports its progress through the
    tracker, and returns the final answer. It doesn't decide what's correct: errors
    propagate to the orchestrator."""

    id: HarnessId

    def describe(self) -> dict[str, Any]: ...

    async def run(self, turn: Turn, tracker: RunTracker, emit: Emit) -> str: ...
