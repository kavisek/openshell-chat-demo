from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import grpc
import pytest
from langchain_core.messages import AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from nat.data_models.intermediate_step import (
    IntermediateStep,
    IntermediateStepPayload,
    IntermediateStepType,
    StreamEventData,
    TraceMetadata,
    UsageInfo,
)
from nat.data_models.invocation_node import InvocationNode
from nat.data_models.token_usage import TokenUsageBaseModel

from agent.harness import RunParams, Turn
from agent.harness.drivers import CrusoeModel, SandboxShell
from agent.sandboxes import READY, SandboxManager


def step(kind: IntermediateStepType, uuid: str = "llm-1", **payload: Any) -> IntermediateStep:
    return IntermediateStep(
        parent_id="root",
        function_ancestry=InvocationNode(function_id="f", function_name="agent"),
        payload=IntermediateStepPayload(event_type=kind, UUID=uuid, **payload),
    )


def token_step(content: str = "", thinking: str = "", uuid: str = "llm-1") -> IntermediateStep:
    kwargs = {"reasoning_content": thinking} if thinking else {}
    chunk = ChatGenerationChunk(message=AIMessageChunk(content=content, additional_kwargs=kwargs))
    return step(IntermediateStepType.LLM_NEW_TOKEN, uuid, name="gemma",
                data=StreamEventData(chunk=content),
                metadata=TraceMetadata(chat_responses=[chunk]))


def llm_end_step(prompt: int, completion: int, tool_calls: list[dict[str, Any]] | None = None,
                 uuid: str = "llm-1") -> IntermediateStep:
    message = AIMessageChunk(content="", tool_calls=[
        {"name": c["name"], "args": c["args"], "id": f"call-{i}"}
        for i, c in enumerate(tool_calls or [])
    ])
    usage = TokenUsageBaseModel(prompt_tokens=prompt, completion_tokens=completion,
                                total_tokens=prompt + completion)
    return step(IntermediateStepType.LLM_END, uuid, name="gemma",
                usage_info=UsageInfo(token_usage=usage, num_llm_calls=1),
                metadata=TraceMetadata(chat_responses=[ChatGenerationChunk(message=message)]))


def tool_steps(command: str, output: str, uuid: str = "tool-1") -> list[IntermediateStep]:
    return [
        step(IntermediateStepType.TOOL_START, uuid, name="shell",
             data=StreamEventData(input=repr({"command": command}))),
        step(IntermediateStepType.TOOL_END, uuid, name="shell",
             data=StreamEventData(output=ToolMessage(content=output, tool_call_id="call-0"))),
    ]


class NotFound(Exception):
    def code(self) -> grpc.StatusCode:
        return grpc.StatusCode.NOT_FOUND


class FakeSandboxClient:
    """An in-memory stand-in for `openshell.SandboxClient`."""

    def __init__(self) -> None:
        self.sandboxes: dict[str, list[str]] = {}
        self.created: list[str] = []
        self.specs: list[Any] = []
        self.deleted: list[str] = []

    def health(self) -> Any:
        return SimpleNamespace(version="test")

    def get(self, name: str, *, workspace: str) -> Any:
        if name not in self.sandboxes:
            raise NotFound(name)
        return SimpleNamespace(name=name, phase=READY)

    def create(self, *, workspace: str, name: str | None = None, spec: Any = None) -> Any:
        assert name is not None
        self.sandboxes[name] = []
        self.specs.append(spec)
        self.created.append(name)
        return SimpleNamespace(name=name)

    def wait_ready(self, name: str, *, workspace: str, timeout_seconds: float = 300) -> Any:
        return self.get(name, workspace=workspace)

    def exec(self, sandbox: str, command: list[str], *, workspace: str,
             timeout_seconds: int | None) -> Any:
        self.sandboxes[sandbox].append(command[-1])
        return SimpleNamespace(exit_code=0, stdout=f"ran {command[-1]}\n", stderr="")

    def delete(self, name: str, *, workspace: str, allow_missing: bool = False) -> Any:
        self.sandboxes.pop(name, None)
        self.deleted.append(name)

    def wait_deleted(self, name: str, *, workspace: str, timeout_seconds: float = 60) -> Any:
        assert name not in self.sandboxes

    def list_all(self, *, workspace: str) -> list[Any]:
        return [SimpleNamespace(name=n, id=f"id-{n}", phase=READY) for n in self.sandboxes]


@pytest.fixture
def fake_client() -> FakeSandboxClient:
    return FakeSandboxClient()


# --- Harness builders and fakes ----------------------------------------------------


def a_turn(content: str = "Is 221 prime? Check it in the sandbox with factor.", *,
           chat_id: str = "abc123", history: list[dict[str, str]] | None = None,
           **params: Any) -> Turn:
    """A turn with sensible defaults. A test states only what matters to it."""
    messages = [*(history or []), {"role": "user", "content": content}]
    return Turn(chat_id=chat_id, messages=messages, params=RunParams(**params))


def a_model() -> CrusoeModel:
    return CrusoeModel(model_name="deepseek-ai/DeepSeek-V4.1-Flash",
                       base_url="https://crusoe.invalid/v1", api_key="test-key")


@pytest.fixture
def shell(fake_client: FakeSandboxClient) -> SandboxShell:
    """The real shell driver over the in-memory sandbox client."""
    manager = SandboxManager(fake_client, "default")
    return SandboxShell(lambda: manager)


class Recorder:
    """Collects the events a harness emits, for assertions on their shape."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def __call__(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def types(self) -> list[str]:
        return [e["type"] for e in self.events]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["type"] == kind]
