"""Drivers: the only harness code that talks to outside systems.

Each driver exposes actions in the app's terms (run a command in a chat's sandbox,
build a model client with a panel's parameters) and hides the transport. Adapters get
drivers through their constructors, so tests can pass fakes.
"""

from __future__ import annotations

import asyncio
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from pydantic import SecretStr

from agent.crusoe import THINKING, ReasoningChatOpenAI
from agent.harness.base import RunParams
from agent.sandboxes import SandboxManager

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
# Wikipedia asks API clients to identify themselves.
USER_AGENT = "openshell-demo-chat/0.1 (OpenShell sandbox web search)"
# One request: the top results, each with its URL and the first sentences of its article.
_JQ = (
    'if (.query.pages // []) == [] then "No results." else '
    '(.query.pages | sort_by(.index)[] | '
    '"## \\(.title)\\n\\(.fullurl)\\n\\(.extract // "")\\n") end'
)


def wikipedia_command(query: str, limit: int = 5) -> str:
    """The sandbox command that searches Wikipedia. Every argument is shell-quoted, so the
    query can't inject commands."""
    params = {
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "search", "gsrsearch": query, "gsrlimit": str(limit),
        "prop": "extracts|info", "exintro": "1", "explaintext": "1", "exsentences": "3",
        "exlimit": str(limit), "inprop": "url",
    }
    args = " ".join(f"--data-urlencode {shlex.quote(f'{k}={v}')}" for k, v in params.items())
    return (f"curl -sS --fail-with-body --max-time 20 -A {shlex.quote(USER_AGENT)} "
            f"-G {WIKIPEDIA_API} {args} | jq -r {shlex.quote(_JQ)}")


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... [truncated {len(text) - limit} characters]"


def package_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


class SandboxShell:
    """Runs commands in a chat's OpenShell sandbox, and formats the result for a
    model. `manager` is a callable so the gRPC connection opens on first use."""

    def __init__(self, manager: Callable[[], SandboxManager], timeout_seconds: int = 60,
                 max_output_chars: int = 8000) -> None:
        self._manager = manager
        self.timeout_seconds = timeout_seconds
        self.max_output_chars = max_output_chars

    async def run(self, chat_id: str, command: str) -> str:
        result = await asyncio.to_thread(self._manager().run, chat_id, command,
                                         self.timeout_seconds)
        limit = self.max_output_chars
        return (
            f"sandbox: {result.sandbox}{' (created)' if result.created else ''}\n"
            f"exit_code: {result.exit_code}\n"
            f"stdout:\n{clip(result.stdout, limit)}\n"
            f"stderr:\n{clip(result.stderr, limit)}"
        )

    async def web_search(self, chat_id: str, query: str) -> str:
        """Searches Wikipedia from the chat's sandbox. The request goes through the
        sandbox's supervisor, whose policy allows only Wikipedia (sandbox/policy.yaml)."""
        return await self.run(chat_id, wikipedia_command(query))


@dataclass(frozen=True)
class CrusoeModel:
    """A model on Crusoe Managed Inference, and the clients each framework needs."""

    model_name: str
    base_url: str
    api_key: str
    request_timeout: float = 120

    @classmethod
    def from_nat(cls, llm: Any) -> CrusoeModel:
        """Reads the model from the NAT workflow's `crusoe` LLM config, so every
        harness uses the model that workflow.yml names."""
        key = llm.api_key.get_secret_value() if getattr(llm, "api_key", None) else ""
        return cls(model_name=llm.model_name, base_url=llm.base_url, api_key=key,
                   request_timeout=getattr(llm, "request_timeout", 120))

    def langchain(self, params: RunParams) -> Any:
        """A LangChain chat model that keeps Crusoe's thinking. For Deep Agents."""
        return ReasoningChatOpenAI(
            model=self.model_name, base_url=self.base_url, api_key=SecretStr(self.api_key),
            temperature=params.temperature, max_completion_tokens=params.max_tokens,
            timeout=self.request_timeout, streaming=True, stream_usage=True,
            extra_body=THINKING if params.thinking else None,
        )

    def strands(self, params: RunParams) -> Any:
        """A Strands model on Crusoe's OpenAI-compatible API. For Strands Agents."""
        from strands.models.openai import OpenAIModel

        options: dict[str, Any] = {"temperature": params.temperature}
        if params.max_tokens:
            options["max_tokens"] = params.max_tokens
        if params.thinking:
            options["extra_body"] = THINKING
        return OpenAIModel(
            client_args={"api_key": self.api_key, "base_url": self.base_url,
                         "timeout": self.request_timeout},
            model_id=self.model_name, params=options)

    def litellm(self, params: RunParams) -> Any:
        """An ADK model that calls Crusoe through LiteLLM's OpenAI-compatible route."""
        from google.adk.models.lite_llm import LiteLlm

        options: dict[str, Any] = {"temperature": params.temperature,
                                   "stream_options": {"include_usage": True}}
        if params.max_tokens:
            options["max_tokens"] = params.max_tokens
        if params.thinking:
            options["extra_body"] = THINKING
        return LiteLlm(model=f"openai/{self.model_name}", api_base=self.base_url,
                       api_key=self.api_key, **options)
