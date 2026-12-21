"""Chat history: chats, their panels, and the panels' messages.

Revision ID: 0001
Revises:
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chats",
        sa.Column("id", sa.String(14), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_chats_updated_at", "chats", ["updated_at"])
    op.create_table(
        "panels",
        sa.Column("id", sa.String(14), primary_key=True),
        sa.Column("chat_id", sa.String(14),
                  sa.ForeignKey("chats.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("harness", sa.String(32), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
    )
    op.create_index("ix_panels_chat_id", "panels", ["chat_id"])
    op.create_table(
        "messages",
        sa.Column("panel_id", sa.String(14),
                  sa.ForeignKey("panels.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("message_id", sa.String(32), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trace", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("messages")
    op.drop_index("ix_panels_chat_id", table_name="panels")
    op.drop_table("panels")
    op.drop_index("ix_chats_updated_at", table_name="chats")
    op.drop_table("chats")
