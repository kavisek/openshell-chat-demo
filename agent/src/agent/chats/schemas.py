"""The chat history API's request and response models. Field names are camelCase on
the wire, to match the frontend's Chat type, and times are milliseconds since the
epoch."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

ID = r"^[A-Za-z0-9][A-Za-z0-9-]{0,13}$"


class _Camel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class MessageDoc(_Camel):
    id: str = Field(pattern=r"^[A-Za-z0-9-]{1,32}$")
    role: Literal["user", "assistant"]
    content: str
    created_at: int = Field(ge=0)
    trace: dict[str, Any] | None = None


class PanelDoc(_Camel):
    id: str = Field(pattern=ID)
    harness: Literal["nat", "deepagents", "adk", "strands"]
    params: dict[str, Any]
    messages: list[MessageDoc] = Field(default_factory=list, max_length=2000)


class ChatDoc(_Camel):
    """A whole chat, as the frontend stores it. PUT replaces the stored chat."""

    id: str = Field(pattern=ID)
    title: str = Field(max_length=200)
    created_at: int = Field(ge=0)
    updated_at: int = Field(ge=0)
    panels: list[PanelDoc] = Field(min_length=1, max_length=2)


class ChatSummary(_Camel):
    id: str
    title: str
    created_at: int
    updated_at: int
    turns: int
    harnesses: list[str]


class ChatPage(_Camel):
    items: list[ChatSummary]
    limit: int
    offset: int
