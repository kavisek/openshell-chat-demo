"""Chat history logic. Takes a session, knows nothing about HTTP."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from agent.chats.models import ChatRow, MessageRow, PanelRow
from agent.chats.schemas import ChatDoc, ChatSummary, MessageDoc, PanelDoc


class ChatNotFound(Exception):
    def __init__(self, chat_id: str) -> None:
        super().__init__(chat_id)
        self.chat_id = chat_id


class PanelOwnedElsewhere(Exception):
    """A panel ID in the request already belongs to another chat."""


def _dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, UTC)


def _ms(dt: datetime) -> int:
    return round(dt.timestamp() * 1000)


def _to_doc(chat: ChatRow) -> ChatDoc:
    return ChatDoc(
        id=chat.id, title=chat.title, created_at=_ms(chat.created_at),
        updated_at=_ms(chat.updated_at),
        panels=[PanelDoc(id=p.id, harness=p.harness, params=p.params,  # type: ignore[arg-type]
                         messages=[MessageDoc(id=m.message_id, role=m.role,  # type: ignore[arg-type]
                                              content=m.content, created_at=_ms(m.created_at),
                                              trace=m.trace) for m in p.messages])
                for p in chat.panels])


async def list_chats(session: AsyncSession, limit: int, offset: int) -> list[ChatSummary]:
    """The most recently updated chats first, with turn counts but no messages."""
    turns = (select(PanelRow.chat_id, PanelRow.id.label("panel_id"),
                    func.count(MessageRow.position).label("users"))
             .join(MessageRow, (MessageRow.panel_id == PanelRow.id) & (MessageRow.role == "user"),
                   isouter=True)
             .group_by(PanelRow.chat_id, PanelRow.id).subquery())
    per_chat = (select(turns.c.chat_id, func.max(turns.c.users).label("turns"))
                .group_by(turns.c.chat_id).subquery())
    rows = (await session.execute(
        select(ChatRow, func.coalesce(per_chat.c.turns, 0))
        .outerjoin(per_chat, per_chat.c.chat_id == ChatRow.id)
        .options(selectinload(ChatRow.panels))
        .order_by(ChatRow.updated_at.desc()).limit(limit).offset(offset))).all()
    return [ChatSummary(id=c.id, title=c.title, created_at=_ms(c.created_at),
                        updated_at=_ms(c.updated_at), turns=int(n),
                        harnesses=[p.harness for p in c.panels]) for c, n in rows]


async def get_chat(session: AsyncSession, chat_id: str) -> ChatDoc:
    chat = await session.scalar(
        select(ChatRow).where(ChatRow.id == chat_id)
        .options(selectinload(ChatRow.panels).selectinload(PanelRow.messages)))
    if chat is None:
        raise ChatNotFound(chat_id)
    return _to_doc(chat)


async def save_chat(session: AsyncSession, doc: ChatDoc) -> bool:
    """Replaces the stored chat with `doc`, in one transaction. Returns True if the
    chat is new."""
    panel_ids = [p.id for p in doc.panels]
    clash = await session.scalar(
        select(PanelRow.id).where(PanelRow.id.in_(panel_ids), PanelRow.chat_id != doc.id))
    if clash is not None:
        raise PanelOwnedElsewhere(clash)
    existing = await session.get(ChatRow, doc.id)
    if existing is None:
        session.add(ChatRow(id=doc.id, title=doc.title, created_at=_dt(doc.created_at),
                            updated_at=_dt(doc.updated_at)))
    else:
        existing.title, existing.updated_at = doc.title, _dt(doc.updated_at)
        # Replacing the children is simpler than diffing them, and a chat is small.
        await session.execute(delete(PanelRow).where(PanelRow.chat_id == doc.id))
    await session.flush()
    for i, p in enumerate(doc.panels):
        session.add(PanelRow(id=p.id, chat_id=doc.id, position=i, harness=p.harness,
                             params=p.params))
        for j, m in enumerate(p.messages):
            session.add(MessageRow(panel_id=p.id, position=j, message_id=m.id,
                                   role=m.role, content=m.content,
                                   created_at=_dt(m.created_at), trace=m.trace))
    await session.commit()
    return existing is None


async def delete_chat(session: AsyncSession, chat_id: str) -> None:
    result = await session.execute(delete(ChatRow).where(ChatRow.id == chat_id))
    await session.commit()
    if getattr(result, "rowcount", 0) == 0:
        raise ChatNotFound(chat_id)
