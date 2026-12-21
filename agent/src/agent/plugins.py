"""NeMo Agent Toolkit components: two LLM providers and an OpenShell shell tool.

- `crusoe`: a model on Crusoe Managed Inference. The workflow uses this one.
- `ollama`: a model served by Ollama on the host, for running without Crusoe.
- `openshell_shell`: runs a command in the current chat's OpenShell sandbox.
- `openshell_web_search`: searches Wikipedia from the current chat's sandbox.

Importing this module registers all four with NAT, which is what the `nat.components`
entry point in pyproject.toml does for the `nat` CLI.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from nat.builder.builder import Builder
from nat.builder.context import Context
from nat.builder.framework_enum import LLMFrameworkEnum
from nat.builder.function_info import FunctionInfo
from nat.builder.llm import LLMProviderInfo
from nat.cli.register_workflow import (
    register_function,
    register_llm_client,
    register_llm_provider,
)
from nat.data_models.common import OptionalSecretStr
from nat.data_models.function import FunctionBaseConfig
from nat.data_models.llm import LLMBaseConfig
from pydantic import Field

from agent.crusoe import CRUSOE_BASE_URL
from agent.harness.drivers import SandboxShell
from agent.harness.prompts import SHELL_DOC, WEB_SEARCH_DOC
from agent.sandboxes import get_manager

# --- LLMs --------------------------------------------------------------------------


class CrusoeModelConfig(LLMBaseConfig, name="crusoe"):
    """A model on Crusoe Managed Inference's OpenAI-compatible API."""

    model_name: str = Field(description="The model ID, such as deepseek-ai/DeepSeek-V4.1-Flash.")
    base_url: str = Field(default=CRUSOE_BASE_URL, description="The API base URL.")
    api_key: OptionalSecretStr = Field(default=None, description="The Crusoe API key.")
    thinking: bool = Field(
        default=True,
        description='Ask the model to think first. Sends `thinking: {"type": "enabled"}`.',
    )
    temperature: float | None = None
    max_tokens: int | None = Field(default=None, description="Cap on output tokens per call.")
    request_timeout: float = Field(default=120, description="Per-request timeout, in seconds.")


@register_llm_provider(config_type=CrusoeModelConfig)
async def crusoe_provider(config: CrusoeModelConfig, _builder: Builder) -> AsyncIterator[
    LLMProviderInfo
]:
    yield LLMProviderInfo(config=config, description="A model on Crusoe Managed Inference.")


@register_llm_client(config_type=CrusoeModelConfig, wrapper_type=LLMFrameworkEnum.LANGCHAIN)
async def crusoe_langchain(config: CrusoeModelConfig, _builder: Builder) -> AsyncIterator[object]:
    from agent.crusoe import THINKING, ReasoningChatOpenAI

    if config.api_key is None or not config.api_key.get_secret_value():
        raise ValueError("Set CRUSOE_API_KEY. See the README's Crusoe API key section.")
    yield ReasoningChatOpenAI(
        model=config.model_name,
        base_url=config.base_url,
        api_key=config.api_key,
        temperature=config.temperature,
        max_completion_tokens=config.max_tokens,
        timeout=config.request_timeout,
        streaming=True,
        stream_usage=True,
        extra_body=THINKING if config.thinking else None,
    )


class OllamaModelConfig(LLMBaseConfig, name="ollama"):
    """A model served by Ollama's native API.

    NAT's built-in `openai` provider works against Ollama's OpenAI-compatible
    endpoint, but LangChain's OpenAI client drops the `reasoning` field that carries
    the model's thinking. `ChatOllama` keeps it in
    `additional_kwargs["reasoning_content"]`, and still reports token usage.
    """

    model_name: str = Field(description="The Ollama model tag, such as gemma4:e4b-mlx.")
    base_url: str = Field(default="http://localhost:11434", description="The Ollama server.")
    reasoning: bool = Field(default=True, description="Ask the model to think before answering.")
    temperature: float | None = None
    num_ctx: int | None = Field(default=None, description="Context window, in tokens.")


@register_llm_provider(config_type=OllamaModelConfig)
async def ollama_provider(config: OllamaModelConfig, _builder: Builder) -> AsyncIterator[
    LLMProviderInfo
]:
    yield LLMProviderInfo(config=config, description="A model served by Ollama.")


@register_llm_client(config_type=OllamaModelConfig, wrapper_type=LLMFrameworkEnum.LANGCHAIN)
async def ollama_langchain(config: OllamaModelConfig, _builder: Builder) -> AsyncIterator[object]:
    from langchain_ollama import ChatOllama

    yield ChatOllama(
        model=config.model_name,
        base_url=config.base_url,
        reasoning=config.reasoning,
        temperature=config.temperature,
        num_ctx=config.num_ctx,
    )


# --- Tool --------------------------------------------------------------------------


class OpenShellShellConfig(FunctionBaseConfig, name="openshell_shell"):
    """Runs a shell command in the current chat's OpenShell sandbox."""

    timeout_seconds: int = Field(default=60, description="Per-command time limit.")
    max_output_chars: int = Field(default=8000, description="Truncate stdout and stderr to this.")


@register_function(config_type=OpenShellShellConfig)
async def openshell_shell(config: OpenShellShellConfig, _builder: Builder) -> AsyncIterator[
    FunctionInfo
]:
    # NAT builds tools from its global registry, so this is the one place that looks
    # up the process-wide sandbox manager instead of having it passed in.
    driver = SandboxShell(get_manager, config.timeout_seconds, config.max_output_chars)

    async def shell(command: str) -> str:
        return await driver.run(Context.get().conversation_id or "default", command)

    yield FunctionInfo.from_fn(shell, description=SHELL_DOC)


class OpenShellWebSearchConfig(FunctionBaseConfig, name="openshell_web_search"):
    """Searches Wikipedia from the current chat's OpenShell sandbox."""

    timeout_seconds: int = Field(default=60, description="Per-search time limit.")
    max_output_chars: int = Field(default=8000, description="Truncate results to this.")


@register_function(config_type=OpenShellWebSearchConfig)
async def openshell_web_search(config: OpenShellWebSearchConfig, _builder: Builder) -> (
    AsyncIterator[FunctionInfo]
):
    driver = SandboxShell(get_manager, config.timeout_seconds, config.max_output_chars)

    async def web_search(query: str) -> str:
        return await driver.web_search(Context.get().conversation_id or "default", query)

    yield FunctionInfo.from_fn(web_search, description=WEB_SEARCH_DOC)
