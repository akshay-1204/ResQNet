"""Add versioned embedding spaces and preserve legacy vectors.

Revision ID: e40f92c7186b
Revises: d71a6c4f208e
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from pgvector.sqlalchemy import Vector

revision: str = "e40f92c7186b"
down_revision: Union[str, None] = "d71a6c4f208e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "document_embedding_sets",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("document_version_id", sa.BigInteger(), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("dimensions", sa.Integer(), server_default="2048", nullable=False),
        sa.Column("status", sa.String(20), server_default="PROCESSING", nullable=False),
        sa.Column("expected_chunks", sa.Integer(), server_default="0", nullable=False),
        sa.Column("embedded_chunks", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failure_category", sa.String(48)),
        sa.Column("is_legacy_backfill", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("document_version_id", "provider", "model", "dimensions", name="uq_document_embedding_set_space"),
        sa.CheckConstraint("provider IN ('NVIDIA','GEMINI')", name="ck_document_embedding_set_provider"),
        sa.CheckConstraint("dimensions = 2048", name="ck_document_embedding_set_dimensions"),
        sa.CheckConstraint("status IN ('PROCESSING','FAILED','READY')", name="ck_document_embedding_set_status"),
        sa.CheckConstraint("expected_chunks >= 0 AND embedded_chunks >= 0", name="ck_document_embedding_set_counts"),
    )
    op.create_index("ix_document_embedding_sets_document_version_id", "document_embedding_sets", ["document_version_id"])

    op.create_table(
        "document_chunk_embeddings",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("embedding_set_id", sa.BigInteger(), nullable=False),
        sa.Column("document_chunk_id", sa.BigInteger(), nullable=False),
        sa.Column("dimensions", sa.Integer(), server_default="2048", nullable=False),
        sa.Column("embedding", Vector(2048), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["embedding_set_id"], ["document_embedding_sets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_chunk_id"], ["document_chunks.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("embedding_set_id", "document_chunk_id", name="uq_document_chunk_embedding_set_chunk"),
        sa.CheckConstraint("dimensions = 2048", name="ck_document_chunk_embedding_dimensions"),
    )
    op.create_index("ix_document_chunk_embeddings_embedding_set_id", "document_chunk_embeddings", ["embedding_set_id"])
    op.create_index("ix_document_chunk_embeddings_document_chunk_id", "document_chunk_embeddings", ["document_chunk_id"])

    op.create_table(
        "embedding_provider_settings",
        sa.Column("id", sa.Integer(), server_default="1", primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("dimensions", sa.Integer(), server_default="2048", nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.CheckConstraint("id = 1", name="ck_embedding_provider_settings_singleton"),
        sa.CheckConstraint("provider IN ('NVIDIA','GEMINI')", name="ck_embedding_provider_settings_provider"),
        sa.CheckConstraint("dimensions = 2048", name="ck_embedding_provider_settings_dimensions"),
    )

    # Backfill only complete historical versions with a known NVIDIA model.
    # Unknown, mixed-model, non-versioned, or partial chunks remain untouched
    # and cannot be retrieved through the new provider-aware path.
    op.execute(sa.text("""
        INSERT INTO document_embedding_sets
            (document_version_id, provider, model, dimensions, status,
             expected_chunks, embedded_chunks, is_legacy_backfill)
        SELECT dv.id, 'NVIDIA', c.metadata->>'embedding_model', 2048, 'READY',
               dv.total_chunks, dv.embedded_chunks, true
          FROM document_versions dv
          JOIN document_chunks c ON c.document_version_id = dv.id
         WHERE dv.processing_status IN ('COMPLETED', 'ARCHIVED')
           AND dv.total_chunks > 0
           AND dv.total_chunks = dv.embedded_chunks
           AND c.embedding IS NOT NULL
           AND c.metadata->>'embedding_model' LIKE 'nvidia/%'
         GROUP BY dv.id, dv.total_chunks, dv.embedded_chunks, c.metadata->>'embedding_model'
        HAVING COUNT(*) = dv.total_chunks
           AND COUNT(DISTINCT c.metadata->>'embedding_model') = 1
    """))
    op.execute(sa.text("""
        INSERT INTO document_chunk_embeddings
            (embedding_set_id, document_chunk_id, dimensions, embedding)
        SELECT s.id, c.id, 2048, c.embedding
          FROM document_embedding_sets s
          JOIN document_chunks c ON c.document_version_id = s.document_version_id
         WHERE s.is_legacy_backfill = true
           AND c.metadata->>'embedding_model' = s.model
    """))


def downgrade() -> None:
    # Runtime-created provider data may not be represented in the old single
    # vector column. Refuse downgrade before making any schema changes.
    if context.is_offline_mode():
        raise RuntimeError("Embedding provider downgrade requires a live database safety check")
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT EXISTS (SELECT 1 FROM embedding_provider_settings)")).scalar():
        raise RuntimeError("Embedding provider settings exist; preserve provider configuration before downgrade")
    if bind.execute(sa.text("SELECT EXISTS (SELECT 1 FROM document_embedding_sets WHERE is_legacy_backfill = false)")).scalar():
        raise RuntimeError("Runtime embedding sets exist; downgrade would discard provider-specific vectors")
    op.drop_table("embedding_provider_settings")
    op.drop_table("document_chunk_embeddings")
    op.drop_table("document_embedding_sets")
