from nat.data_models.intermediate_step import IntermediateStepType

from agent.events import StepTranslator
from tests.conftest import llm_end_step, step, token_step, tool_steps


def test_thinking_and_answer_tokens_are_separate_streams() -> None:
    t = StepTranslator()
    t.translate(step(IntermediateStepType.LLM_START, name="gemma"))
    assert t.translate(token_step(thinking="Let me check.")) == [
        {"type": "thinking", "call": 1, "delta": "Let me check."}
    ]
    assert t.translate(token_step(content="Hi")) == [{"type": "token", "call": 1, "delta": "Hi"}]


def test_llm_end_reports_usage_and_tool_calls_and_sums_totals() -> None:
    t = StepTranslator()
    t.translate(step(IntermediateStepType.LLM_START, name="gemma"))
    [first] = t.translate(llm_end_step(100, 20, [{"name": "shell", "args": {"command": "ls"}}]))
    t.translate(step(IntermediateStepType.LLM_START, "llm-2", name="gemma"))
    [second] = t.translate(llm_end_step(150, 30, uuid="llm-2"))
    assert first["call"] == 1 and second["call"] == 2
    assert first["usage"]["prompt_tokens"] == 100
    assert first["tool_calls"] == [{"name": "shell", "args": {"command": "ls"}}]
    summary = t.tracker.summary()
    assert summary["usage"]["prompt_tokens"] == 250
    assert summary["usage"]["completion_tokens"] == 50
    assert summary["usage"]["total_tokens"] == 300
    assert summary["llm_calls"] == 2


def test_tool_steps_carry_parsed_input_and_output_text() -> None:
    t = StepTranslator()
    start, end = (t.translate(s)[0] for s in tool_steps("uname -a", "exit_code: 0"))
    assert start["input"] == {"command": "uname -a"}
    assert end["output"] == "exit_code: 0"
    assert start["id"] == end["id"]
    assert t.tracker.summary()["tool_calls"] == 1


def test_other_steps_are_dropped() -> None:
    assert StepTranslator().translate(step(IntermediateStepType.FUNCTION_START)) == []
