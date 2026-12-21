"""The chat history HTTP API. Parses requests, calls the service, and keeps the Redis
cache in step: reads go through the cache, and writes invalidate it."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response, status

from agent.cache import CacheDep
from agent.chats import service
from agent.chats.schemas import ID, ChatDoc, ChatPage
from agent.db import SessionDep

router = APIRouter()

ChatId = Annotated[str, Path(pattern=ID)]
LIST_KEY = "chats:recent"
DEFAULT_LIMIT = 50


def _chat_key(chat_id: str) -> str:
    return f"chat:{chat_id}"


@router.get("", response_model=ChatPage, response_model_by_alias=True)
async def list_chats(session: SessionDep, cache: CacheDep,
                     limit: Annotated[int, Query(ge=1, le=200)] = DEFAULT_LIMIT,
                     offset: Annotated[int, Query(ge=0)] = 0) -> ChatPage:
    # Only the first page, which the sidebar loads, is cached.
    cacheable = limit == DEFAULT_LIMIT and offset == 0
    if cacheable and (hit := await cache.get(LIST_KEY)) is not None:
        return ChatPage.model_validate(hit)
    page = ChatPage(items=await service.list_chats(session, limit, offset), limit=limit,
                    offset=offset)
    if cacheable:
        await cache.set(LIST_KEY, page.model_dump(by_alias=True))
    return page


@router.get("/{chat_id}", response_model=ChatDoc, response_model_by_alias=True)
async def get_chat(chat_id: ChatId, session: SessionDep, cache: CacheDep) -> ChatDoc:
    if (hit := await cache.get(_chat_key(chat_id))) is not None:
        return ChatDoc.model_validate(hit)
    chat = await service.get_chat(session, chat_id)
    await cache.set(_chat_key(chat_id), chat.model_dump(by_alias=True))
    return chat


@router.put("/{chat_id}", response_model=ChatDoc, response_model_by_alias=True)
async def put_chat(chat_id: ChatId, doc: ChatDoc, response: Response, session: SessionDep,
                   cache: CacheDep) -> ChatDoc:
    if doc.id != chat_id:
        raise HTTPException(422, "The body's id must match the path.")
    created = await service.save_chat(session, doc)
    await cache.delete(_chat_key(chat_id), LIST_KEY)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return doc


@router.delete("/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat(chat_id: ChatId, session: SessionDep, cache: CacheDep) -> None:
    await service.delete_chat(session, chat_id)
    await cache.delete(_chat_key(chat_id), LIST_KEY)
