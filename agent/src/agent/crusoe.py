"""A LangChain chat client for Crusoe Managed Inference.

Crusoe serves an OpenAI-compatible API at https://api.inference.crusoecloud.com/v1,
so `ChatOpenAI` handles requests, tool calls, and token usage. Two things need help:

- Thinking. Crusoe streams it as `delta.reasoning` (DeepSeek) or
  `delta.reasoning_content` (Gemma), which `ChatOpenAI` drops. This client copies
  either field into `additional_kwargs["reasoning_content"]`, where the agent's event
  translator reads it, as it does for the Ollama client.
- Reasoning tokens. Some models report them as a top-level `usage.reasoning_tokens`
  instead of under `completion_tokens_details`. This client records both.

It also applies per-request parameters from `REQUEST_PARAMS`. The NAT workflow builds
its LLM once, at startup, so the chat API sets this context variable for each run to
give every chat panel its own temperature, output limit, and thinking setting.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, TypedDict

import httpx
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_openai import ChatOpenAI

CRUSOE_BASE_URL = "https://api.inference.crusoecloud.com/v1"

REASONING_FIELDS = ("reasoning_content", "reasoning")


class RequestParams(TypedDict, total=False):
    temperature: float
    max_tokens: int | None
    thinking: bool


REQUEST_PARAMS: ContextVar[RequestParams | None] = ContextVar("crusoe_request_params",
                                                              default=None)

THINKING = {"thinking": {"type": "enabled"}}


def apply_params(payload: dict[str, Any], params: RequestParams) -> dict[str, Any]:
    """Overrides a chat completions request body with one run's parameters."""
    if "temperature" in params:
        payload["temperature"] = params["temperature"]
    if "max_tokens" in params:
        payload.pop("max_tokens", None)
        payload.pop("max_completion_tokens", None)
        if params["max_tokens"]:
            payload["max_completion_tokens"] = params["max_tokens"]
    if "thinking" in params:
        extra = {k: v for k, v in (payload.get("extra_body") or {}).items() if k != "thinking"}
        if params["thinking"]:
            extra |= THINKING
        payload["extra_body"] = extra or None
    return payload


class ReasoningChatOpenAI(ChatOpenAI):
    def _get_request_payload(self, input_: Any, *, stop: list[str] | None = None,
                             **kwargs: Any) -> dict[str, Any]:
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        params = REQUEST_PARAMS.get()
        return apply_params(payload, params) if params else payload

    def _convert_chunk_to_generation_chunk(
        self,
        chunk: dict[str, Any],
        default_chunk_class: type,
        base_generation_info: dict[str, Any] | None,
    ) -> ChatGenerationChunk | None:
        generation = super()._convert_chunk_to_generation_chunk(
            chunk, default_chunk_class, base_generation_info
        )
        if generation is None or not isinstance(generation.message, AIMessageChunk):
            return generation
        message = generation.message

        choices = chunk.get("choices") or []
        delta = (choices[0] or {}).get("delta") or {} if choices else {}
        thinking = next((delta[f] for f in REASONING_FIELDS if delta.get(f)), None)
        if thinking:
            message.additional_kwargs["reasoning_content"] = thinking

        usage = chunk.get("usage") or {}
        top_level = usage.get("reasoning_tokens")
        if top_level and message.usage_metadata is not None:
            details = dict(message.usage_metadata.get("output_token_details") or {})
            if not details.get("reasoning"):
                details["reasoning"] = int(top_level)
                message.usage_metadata["output_token_details"] = details  # type: ignore[typeddict-item]
        return generation


async def model_pricing(base_url: str, api_key: str, model: str) -> dict[str, Any] | None:
    """The model's entry from Crusoe's /models, which includes its per-token prices."""
    async with httpx.AsyncClient(timeout=5) as client:
        r = await client.get(f"{base_url}/models", headers={"authorization": f"Bearer {api_key}"})
        r.raise_for_status()
    for entry in r.json().get("data", []):
        if entry.get("id") == model:
            pricing: dict[str, Any] | None = entry.get("pricing")
            return pricing
    return None
