"""The chat history tables. A chat has panels, and a panel has messages. Alembic owns
the schema: see migrations/versions."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent.db import Base

# JSONB in Postgres, plain JSON elsewhere.
Json = JSON().with_variant(JSONB(), "postgresql")


class ChatRow(Base):
    __tablename__ = "chats"

    id: Mapped[str] = mapped_column(String(14), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    panels: Mapped[list[PanelRow]] = relationship(
        back_populates="chat", cascade="all, delete-orphan", order_by="PanelRow.position")


class PanelRow(Base):
    __tablename__ = "panels"

    id: Mapped[str] = mapped_column(String(14), primary_key=True)
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    harness: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict[str, Any]] = mapped_column(Json)
    chat: Mapped[ChatRow] = relationship(back_populates="panels")
    messages: Mapped[list[MessageRow]] = relationship(
        back_populates="panel", cascade="all, delete-orphan", order_by="MessageRow.position")


class MessageRow(Base):
    __tablename__ = "messages"

    panel_id: Mapped[str] = mapped_column(ForeignKey("panels.id", ondelete="CASCADE"),
                                          primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The frontend's ID for the message, unique within its panel.
    message_id: Mapped[str] = mapped_column(String(32))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The turn's trace as the UI builds it: LLM calls, tool runs, usage, and cost rates.
    trace: Mapped[dict[str, Any] | None] = mapped_column(Json, nullable=True)
    panel: Mapped[PanelRow] = relationship(back_populates="messages")
