"""admin-managed policy metadata, version activation and durable ingestion jobs

Revision ID: b8a13f2c91d0
Revises: f9389a009a4f
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b8a13f2c91d0"
down_revision: Union[str, Sequence[str], None] = "f9389a009a4f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("sha256", sa.String(64), nullable=True))
    op.add_column("documents", sa.Column("issuing_authority", sa.String(200)))
    op.add_column("documents", sa.Column("description", sa.Text()))
    op.add_column("documents", sa.Column("source_url", sa.Text()))
    op.add_column("documents", sa.Column("publication_date", sa.DateTime(timezone=True)))
    op.add_column("documents", sa.Column("effective_date", sa.DateTime(timezone=True)))
    op.add_column("documents", sa.Column("expiry_date", sa.DateTime(timezone=True)))
    op.add_column("documents", sa.Column("language", sa.String(12), server_default="en", nullable=False))
    op.add_column("documents", sa.Column("applicability", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column("documents", sa.Column("authorized_roles", postgresql.JSONB(), server_default=sa.text("""'["CITIZEN","VOLUNTEER","NGO","ADMIN"]'::jsonb"""), nullable=False))
    op.add_column("documents", sa.Column("document_status", sa.String(20), server_default="UPLOADED", nullable=False))
    op.add_column("documents", sa.Column("active_version_id", sa.BigInteger(), nullable=True))
    op.add_column("documents", sa.Column("archived_at", sa.DateTime(timezone=True)))
    op.create_check_constraint("ck_documents_status", "documents", "document_status IN ('UPLOADED','PROCESSING','READY','FAILED','ARCHIVED')")
    op.create_index("ix_documents_sha256", "documents", ["sha256"])
    op.create_foreign_key("fk_documents_active_version_id_document_versions", "documents", "document_versions", ["active_version_id"], ["id"], use_alter=True)

    op.add_column("document_versions", sa.Column("metadata", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column("document_versions", sa.Column("original_filename", sa.String(240), server_default="document", nullable=False))
    op.create_unique_constraint("uq_document_versions_file_hash", "document_versions", ["file_hash"])
    op.add_column("document_versions", sa.Column("processing_status", sa.String(20), server_default="UPLOADED", nullable=False))
    op.add_column("document_versions", sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("document_versions", sa.Column("activated_at", sa.DateTime(timezone=True)))
    for name in ("total_pages", "extracted_pages", "total_chunks", "embedded_chunks"):
        op.add_column("document_versions", sa.Column(name, sa.Integer(), server_default="0", nullable=False))
    op.create_check_constraint("ck_document_versions_processing_status", "document_versions", "processing_status IN ('UPLOADED','QUEUED','PROCESSING','COMPLETED','FAILED','ARCHIVED')")
    op.create_index("uq_document_versions_one_active", "document_versions", ["document_id"], unique=True, postgresql_where=sa.text("is_active"))

    op.add_column("document_chunks", sa.Column("document_version_id", sa.BigInteger(), nullable=True))
    op.add_column("document_chunks", sa.Column("chunk_index", sa.Integer(), server_default="0", nullable=False))
    op.add_column("document_chunks", sa.Column("section_heading", sa.String(500)))
    op.create_foreign_key("fk_document_chunks_document_version_id_document_versions", "document_chunks", "document_versions", ["document_version_id"], ["id"], ondelete="CASCADE")
    op.create_index("ix_document_chunks_document_version_id", "document_chunks", ["document_version_id"])
    op.create_unique_constraint("uq_document_chunks_version_index", "document_chunks", ["document_version_id", "chunk_index"])

    op.add_column("ingestion_jobs", sa.Column("stage", sa.String(32), server_default="QUEUED", nullable=False))
    for name in ("total_pages", "extracted_pages", "total_chunks", "embedded_chunks", "retry_count"):
        op.add_column("ingestion_jobs", sa.Column(name, sa.Integer(), server_default="0", nullable=False))
    op.add_column("ingestion_jobs", sa.Column("locked_by", sa.String(120)))
    op.add_column("ingestion_jobs", sa.Column("locked_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_ingestion_jobs_document_version", "ingestion_jobs", ["document_version_id"])
    op.create_check_constraint("ck_ingestion_jobs_status", "ingestion_jobs", "status IN ('PENDING','PROCESSING','COMPLETED','FAILED','RETRY_PENDING','CANCELLED','QUEUED')")
    op.create_index("ix_ingestion_jobs_claim", "ingestion_jobs", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_ingestion_jobs_claim", table_name="ingestion_jobs")
    op.drop_constraint("ck_ingestion_jobs_status", "ingestion_jobs", type_="check")
    op.drop_constraint("uq_ingestion_jobs_document_version", "ingestion_jobs", type_="unique")
    for name in ("locked_at", "locked_by", "retry_count", "embedded_chunks", "total_chunks", "extracted_pages", "total_pages", "stage"):
        op.drop_column("ingestion_jobs", name)

    op.drop_constraint("uq_document_chunks_version_index", "document_chunks", type_="unique")
    op.drop_index("ix_document_chunks_document_version_id", table_name="document_chunks")
    op.drop_constraint("fk_document_chunks_document_version_id_document_versions", "document_chunks", type_="foreignkey")
    for name in ("section_heading", "chunk_index", "document_version_id"):
        op.drop_column("document_chunks", name)

    op.drop_index("uq_document_versions_one_active", table_name="document_versions")
    op.drop_constraint("ck_document_versions_processing_status", "document_versions", type_="check")
    for name in ("embedded_chunks", "total_chunks", "extracted_pages", "total_pages", "activated_at", "is_active", "processing_status", "original_filename", "metadata"):
        op.drop_column("document_versions", name)
    op.drop_constraint("uq_document_versions_file_hash", "document_versions", type_="unique")

    op.drop_constraint("fk_documents_active_version_id_document_versions", "documents", type_="foreignkey")
    op.drop_index("ix_documents_sha256", table_name="documents")
    op.drop_constraint("ck_documents_status", "documents", type_="check")
    for name in ("archived_at", "active_version_id", "document_status", "authorized_roles", "applicability", "language", "expiry_date", "effective_date", "publication_date", "source_url", "description", "issuing_authority", "sha256"):
        op.drop_column("documents", name)
