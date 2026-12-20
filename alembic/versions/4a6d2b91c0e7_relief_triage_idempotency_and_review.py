"""relief triage idempotency and review fields

Revision ID: 4a6d2b91c0e7
Revises: 2f3be91cd760
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "4a6d2b91c0e7"
down_revision = "2f3be91cd760"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("relief_requests", sa.Column("adults_count", sa.Integer(), nullable=True))
    op.add_column("relief_requests", sa.Column("children_count", sa.Integer(), nullable=True))
    op.add_column("relief_requests", sa.Column("original_description", sa.Text(), nullable=True))
    op.add_column("relief_requests", sa.Column("contact_phone", sa.String(length=20), nullable=True))
    op.execute("UPDATE relief_requests SET original_description = description WHERE original_description IS NULL")
    op.execute("""
        UPDATE relief_requests AS rr SET contact_phone = u.phone
        FROM citizens AS c JOIN users AS u ON u.id = c.user_id
        WHERE rr.citizen_id = c.id AND rr.contact_phone IS NULL
    """)
    op.add_column("relief_requests", sa.Column("vulnerable_people", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False))
    op.add_column("relief_requests", sa.Column("resource_requirements", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False))
    op.add_column("relief_requests", sa.Column("urgent_requirements", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False))
    op.add_column("relief_requests", sa.Column("preferred_language", sa.String(length=12), server_default="en", nullable=False))
    op.add_column("relief_requests", sa.Column("idempotency_key", sa.String(length=128), nullable=True))
    op.add_column("relief_requests", sa.Column("idempotency_payload_digest", sa.String(length=64), nullable=True))
    op.add_column("relief_requests", sa.Column("priority_reasons", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False))
    op.add_column("relief_requests", sa.Column("priority_overridden_by", sa.BigInteger(), nullable=True))
    op.add_column("relief_requests", sa.Column("priority_override_reason", sa.Text(), nullable=True))
    op.add_column("relief_requests", sa.Column("submitted_location_zone", sa.String(length=12), server_default="UNKNOWN", nullable=False))
    op.add_column("relief_requests", sa.Column("submitted_location_distance_km", sa.Float(), nullable=True))
    op.add_column("relief_requests", sa.Column("submitted_location_config_version", sa.Integer(), nullable=True))
    op.add_column("relief_requests", sa.Column("submitted_location_classified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("fraud_reviews", sa.Column("reviewer_remarks", sa.Text(), nullable=True))
    op.create_foreign_key("fk_relief_requests_priority_overridden_by_users", "relief_requests", "users", ["priority_overridden_by"], ["id"], ondelete="SET NULL")
    op.create_check_constraint("ck_relief_population_nonnegative", "relief_requests", "(adults_count IS NULL OR adults_count >= 0) AND (children_count IS NULL OR children_count >= 0)")
    op.create_check_constraint("ck_relief_population_total", "relief_requests", "(adults_count IS NULL OR children_count IS NULL OR adults_count + children_count <= people_count)")
    op.create_check_constraint("ck_relief_priority_domain", "relief_requests", "priority IN ('CRITICAL','HIGH','MEDIUM','LOW')")
    op.create_check_constraint("ck_relief_request_status_domain", "relief_requests", "status IN ('SUBMITTED','PENDING','UNDER_REVIEW','PENDING_ANALYSIS','MANUAL_REVIEW','AWAITING_APPROVAL','APPROVED','ALLOCATED','DISPATCHED','IN_PROGRESS','PARTIALLY_FULFILLED','DELIVERED','COMPLETED','CANCELLED','REJECTED')")
    op.create_unique_constraint("uq_relief_request_citizen_idempotency", "relief_requests", ["citizen_id", "idempotency_key"])
    op.create_unique_constraint("uq_fraud_review_request", "fraud_reviews", ["request_id"])
    op.create_check_constraint("ck_fraud_review_status_domain", "fraud_reviews", "status IN ('PENDING','CLEARED','CONFIRMED','INVESTIGATE')")
    op.execute("""
        CREATE OR REPLACE FUNCTION resqnet_reject_relief_history_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'relief request status history is append-only'; END;
        $$;
        CREATE TRIGGER trg_relief_request_status_history_immutable
        BEFORE UPDATE OR DELETE ON relief_request_status_history
        FOR EACH ROW EXECUTE FUNCTION resqnet_reject_relief_history_mutation();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_relief_request_status_history_immutable ON relief_request_status_history")
    op.execute("DROP FUNCTION IF EXISTS resqnet_reject_relief_history_mutation()")
    op.drop_constraint("uq_relief_request_citizen_idempotency", "relief_requests", type_="unique")
    op.drop_constraint("ck_fraud_review_status_domain", "fraud_reviews", type_="check")
    op.drop_constraint("uq_fraud_review_request", "fraud_reviews", type_="unique")
    op.drop_constraint("ck_relief_request_status_domain", "relief_requests", type_="check")
    op.drop_constraint("ck_relief_priority_domain", "relief_requests", type_="check")
    op.drop_constraint("ck_relief_population_total", "relief_requests", type_="check")
    op.drop_constraint("ck_relief_population_nonnegative", "relief_requests", type_="check")
    op.drop_constraint("fk_relief_requests_priority_overridden_by_users", "relief_requests", type_="foreignkey")
    op.drop_column("fraud_reviews", "reviewer_remarks")
    for name in (
        "submitted_location_classified_at", "submitted_location_config_version",
        "submitted_location_distance_km", "submitted_location_zone",
        "priority_override_reason", "priority_overridden_by", "priority_reasons",
        "idempotency_payload_digest", "idempotency_key", "preferred_language",
        "urgent_requirements", "resource_requirements", "vulnerable_people", "contact_phone", "original_description", "children_count", "adults_count",
    ):
        op.drop_column("relief_requests", name)
