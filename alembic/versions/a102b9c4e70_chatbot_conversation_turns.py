"""Batch 10 conversation metadata and idempotent turn lifecycle.

Revision ID: a102b9c4e70
Revises: c9b7d51a4e20
"""
from alembic import op
import sqlalchemy as sa

revision = "a102b9c4e70"
down_revision = "c9b7d51a4e20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_conversations", sa.Column("title", sa.String(length=160), server_default="New conversation", nullable=False))
    op.add_column("chat_conversations", sa.Column("language", sa.String(length=12), server_default="en", nullable=False))
    op.add_column("chat_messages", sa.Column("turn_id", sa.String(length=36), nullable=True))
    op.add_column("chat_messages", sa.Column("response_status", sa.String(length=20), server_default="COMPLETED", nullable=False))
    op.add_column("chat_messages", sa.Column("language", sa.String(length=12), server_default="en", nullable=False))
    op.add_column("chat_messages", sa.Column("query_route", sa.String(length=20), nullable=True))
    op.add_column("chat_messages", sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index(
        "uq_chat_messages_turn_sender",
        "chat_messages",
        ["conversation_id", "turn_id", "sender_type"],
        unique=True,
        postgresql_where=sa.text("turn_id IS NOT NULL"),
    )
    op.create_index("ix_chat_conversations_owner_updated", "chat_conversations", ["user_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_chat_conversations_owner_updated", table_name="chat_conversations")
    op.drop_index("uq_chat_messages_turn_sender", table_name="chat_messages")
    op.drop_column("chat_messages", "updated_at")
    op.drop_column("chat_messages", "query_route")
    op.drop_column("chat_messages", "language")
    op.drop_column("chat_messages", "response_status")
    op.drop_column("chat_messages", "turn_id")
    op.drop_column("chat_conversations", "language")
    op.drop_column("chat_conversations", "title")
