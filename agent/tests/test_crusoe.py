from typing import Any

from langchain_core.messages import AIMessageChunk
from pydantic import SecretStr

from agent.crusoe import ReasoningChatOpenAI


def client() -> ReasoningChatOpenAI:
    return ReasoningChatOpenAI(model="m", base_url="https://crusoe.invalid/v1",
                               api_key=SecretStr("k"))


def convert(chunk: dict[str, Any]) -> AIMessageChunk:
    generation = client()._convert_chunk_to_generation_chunk(chunk, AIMessageChunk, {})
    assert generation is not None and isinstance(generation.message, AIMessageChunk)
    return generation.message


def delta(**fields: Any) -> dict[str, Any]:
    return {"choices": [{"index": 0, "delta": {"role": "assistant", **fields}}]}


def test_deepseek_reasoning_field_becomes_reasoning_content() -> None:
    message = convert(delta(content="", reasoning="13 x 17 = 221."))
    assert message.additional_kwargs["reasoning_content"] == "13 x 17 = 221."


def test_gemma_reasoning_content_field_is_kept() -> None:
    message = convert(delta(content="", reasoning_content="Use nproc."))
    assert message.additional_kwargs["reasoning_content"] == "Use nproc."


def test_plain_content_has_no_reasoning() -> None:
    message = convert(delta(content="Hello"))
    assert message.content == "Hello"
    assert "reasoning_content" not in message.additional_kwargs


def test_standard_usage_details_are_parsed() -> None:
    message = convert({"choices": [], "usage": {
        "prompt_tokens": 488, "completion_tokens": 24, "total_tokens": 512,
        "prompt_tokens_details": {"cached_tokens": 384},
        "completion_tokens_details": {"reasoning_tokens": 11}}})
    assert message.usage_metadata is not None
    assert message.usage_metadata["input_token_details"]["cache_read"] == 384
    assert message.usage_metadata["output_token_details"]["reasoning"] == 11


def test_top_level_reasoning_tokens_are_recorded() -> None:
    message = convert({"choices": [], "usage": {
        "prompt_tokens": 67, "completion_tokens": 87, "total_tokens": 154,
        "reasoning_tokens": 73}})
    assert message.usage_metadata is not None
    assert message.usage_metadata["output_token_details"]["reasoning"] == 73
