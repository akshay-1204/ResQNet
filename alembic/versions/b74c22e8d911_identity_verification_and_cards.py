"""identity verification, mobile OTP, and ResQNet identity cards

Revision ID: b74c22e8d911
Revises: 62a851bf92d4
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b74c22e8d911"
down_revision: Union[str, Sequence[str], None] = "62a851bf92d4"
branch_labels = None
depends_on = None

STATUS_VALUES = "'PENDING','UNDER_REVIEW','VERIFIED','REJECTED','SUSPENDED'"


def upgrade() -> None:
    op.add_column("users", sa.Column("phone_verified_at", sa.DateTime(timezone=True), nullable=True))

    org_columns = [
        sa.Column("identity_verification_status", sa.String(30), server_default="PENDING", nullable=False),
        sa.Column("registration_verification_status", sa.String(30), server_default="PENDING", nullable=False),
        sa.Column("registration_authority", sa.String(120), nullable=True),
        sa.Column("operational_areas", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("contact_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_id", sa.BigInteger(), nullable=True),
        sa.Column("verification_remarks", sa.Text(), nullable=True),
    ]
    for column in org_columns:
        op.add_column("organizations", column)
    op.create_foreign_key("fk_organizations_reviewed_by_id_users", "organizations", "users", ["reviewed_by_id"], ["id"], ondelete="SET NULL")
    op.create_check_constraint("ck_organizations_verification_status", "organizations", f"verification_status IN ({STATUS_VALUES})")
    op.create_check_constraint("ck_organizations_identity_status", "organizations", f"identity_verification_status IN ({STATUS_VALUES})")
    op.create_check_constraint("ck_organizations_registration_status", "organizations", f"registration_verification_status IN ({STATUS_VALUES})")

    volunteer_columns = [
        sa.Column("identity_verification_status", sa.String(30), server_default="PENDING", nullable=False),
        sa.Column("operational_readiness_status", sa.String(30), server_default="PENDING", nullable=False),
        sa.Column("certifications", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("operational_areas", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_id", sa.BigInteger(), nullable=True),
        sa.Column("verification_remarks", sa.Text(), nullable=True),
    ]
    for column in volunteer_columns:
        op.add_column("volunteers", column)
    op.create_foreign_key("fk_volunteers_reviewed_by_id_users", "volunteers", "users", ["reviewed_by_id"], ["id"], ondelete="SET NULL")
    op.create_check_constraint("ck_volunteers_verification_status", "volunteers", f"verification_status IN ({STATUS_VALUES})")
    op.create_check_constraint("ck_volunteers_identity_status", "volunteers", f"identity_verification_status IN ({STATUS_VALUES})")
    op.create_check_constraint("ck_volunteers_readiness_status", "volunteers", "operational_readiness_status IN ('PENDING','READY','NOT_READY','SUSPENDED')")

    op.drop_constraint("identity_verifications_status_check", "identity_verifications", type_="check")
    identity_columns = [
        sa.Column("identity_type", sa.String(32), server_default="ALTERNATIVE", nullable=False),
        sa.Column("method", sa.String(24), server_default="MANUAL", nullable=False),
        sa.Column("purpose", sa.String(200), server_default="Identity verification", nullable=False),
        sa.Column("consent_version", sa.String(40), server_default="resqnet-identity-v1", nullable=False),
        sa.Column("consented_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("is_mock", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("under_review_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_id", sa.BigInteger(), nullable=True),
        sa.Column("administrator_remarks", sa.Text(), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_subject_digest", sa.String(128), nullable=True),
        sa.Column("potential_duplicate", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("duplicate_of_id", sa.BigInteger(), nullable=True),
    ]
    for column in identity_columns:
        op.add_column("identity_verifications", column)
    op.alter_column("identity_verifications", "result_metadata", existing_type=postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False)
    op.create_foreign_key("fk_identity_verifications_reviewed_by_id_users", "identity_verifications", "users", ["reviewed_by_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_identity_verifications_duplicate_of_id", "identity_verifications", "identity_verifications", ["duplicate_of_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_identity_verifications_provider_subject_digest", "identity_verifications", ["provider_subject_digest"])
    op.create_check_constraint("ck_identity_verifications_status", "identity_verifications", f"status IN ({STATUS_VALUES},'FAILED')")
    op.create_check_constraint("ck_identity_verifications_type", "identity_verifications", "identity_type IN ('AADHAAR','VOTER_ID','DRIVING_LICENCE','ALTERNATIVE')")
    op.create_check_constraint("ck_identity_verifications_method", "identity_verifications", "method IN ('MOCK','PROVIDER_HOSTED','MANUAL')")
    op.create_index("ix_identity_verifications_submitted_at", "identity_verifications", ["submitted_at"])

    otp_columns = [
        sa.Column("phone_digest", sa.String(128), server_default="", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="5", nullable=False),
        sa.Column("resend_after", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("delivery_mode", sa.String(20), server_default="MOCK", nullable=False),
    ]
    for column in otp_columns:
        op.add_column("otp_challenges", column)
    op.create_check_constraint("ck_otp_challenges_attempts", "otp_challenges", "attempts >= 0 AND max_attempts > 0 AND attempts <= max_attempts")

    op.create_table(
        "identity_verification_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("verification_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=True),
        sa.Column("from_status", sa.String(20), nullable=True),
        sa.Column("to_status", sa.String(20), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["verification_id"], ["identity_verifications.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_identity_verification_events_verification_id", "identity_verification_events", ["verification_id"])
    op.create_table(
        "profile_verification_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("profile_type", sa.String(20), nullable=False),
        sa.Column("profile_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=True),
        sa.Column("from_status", sa.String(20), nullable=True),
        sa.Column("to_status", sa.String(20), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint("profile_type IN ('VOLUNTEER','NGO')", name="ck_profile_verification_event_type"),
    )
    op.create_index("ix_profile_verification_events_profile_id", "profile_verification_events", ["profile_id"])
    op.create_table(
        "identity_webhook_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("event_id_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("payload_digest", sa.String(64), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_table(
        "identity_card_tokens",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("jti_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_identity_card_tokens_user_id", "identity_card_tokens", ["user_id"])
    op.create_index("ix_identity_card_tokens_expires_at", "identity_card_tokens", ["expires_at"])

    op.execute("""
    CREATE FUNCTION resqnet_reject_verification_event_mutation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'verification audit events are append-only';
    END;
    $$;
    CREATE TRIGGER trg_identity_verification_events_immutable
    BEFORE UPDATE OR DELETE ON identity_verification_events
    FOR EACH ROW EXECUTE FUNCTION resqnet_reject_verification_event_mutation();
    CREATE TRIGGER trg_profile_verification_events_immutable
    BEFORE UPDATE OR DELETE ON profile_verification_events
    FOR EACH ROW EXECUTE FUNCTION resqnet_reject_verification_event_mutation();
    """)


def downgrade() -> None:
    op.execute("""
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM identity_verifications WHERE status IN ('UNDER_REVIEW','SUSPENDED'))
        OR EXISTS (SELECT 1 FROM organizations WHERE verification_status IN ('UNDER_REVIEW','SUSPENDED') OR identity_verification_status IN ('UNDER_REVIEW','SUSPENDED') OR registration_verification_status IN ('UNDER_REVIEW','SUSPENDED'))
        OR EXISTS (SELECT 1 FROM volunteers WHERE verification_status IN ('UNDER_REVIEW','SUSPENDED') OR identity_verification_status IN ('UNDER_REVIEW','SUSPENDED'))
      THEN RAISE EXCEPTION 'Cannot downgrade while newer verification statuses are in use'; END IF;
    END $$;
    DROP TRIGGER IF EXISTS trg_identity_verification_events_immutable ON identity_verification_events;
    DROP TRIGGER IF EXISTS trg_profile_verification_events_immutable ON profile_verification_events;
    DROP FUNCTION IF EXISTS resqnet_reject_verification_event_mutation();
    """)
    op.drop_index("ix_identity_card_tokens_expires_at", table_name="identity_card_tokens")
    op.drop_index("ix_identity_card_tokens_user_id", table_name="identity_card_tokens")
    op.drop_table("identity_card_tokens")
    op.drop_table("identity_webhook_events")
    op.drop_index("ix_profile_verification_events_profile_id", table_name="profile_verification_events")
    op.drop_table("profile_verification_events")
    op.drop_index("ix_identity_verification_events_verification_id", table_name="identity_verification_events")
    op.drop_table("identity_verification_events")
    op.drop_constraint("ck_otp_challenges_attempts", "otp_challenges", type_="check")
    for column in ("delivery_mode", "resend_after", "max_attempts", "attempts", "phone_digest"):
        op.drop_column("otp_challenges", column)
    op.drop_index("ix_identity_verifications_submitted_at", table_name="identity_verifications")
    op.drop_index("ix_identity_verifications_provider_subject_digest", table_name="identity_verifications")
    for name in ("ck_identity_verifications_method", "ck_identity_verifications_type", "ck_identity_verifications_status"):
        op.drop_constraint(name, "identity_verifications", type_="check")
    op.create_check_constraint("identity_verifications_status_check", "identity_verifications", "status IN ('PENDING','VERIFIED','REJECTED','FAILED')")
    op.drop_constraint("fk_identity_verifications_reviewed_by_id_users", "identity_verifications", type_="foreignkey")
    op.drop_constraint("fk_identity_verifications_duplicate_of_id", "identity_verifications", type_="foreignkey")
    for column in ("retention_purged_at", "retention_until", "duplicate_of_id", "potential_duplicate", "provider_subject_digest", "administrator_remarks", "reviewed_by_id", "under_review_at", "submitted_at", "is_mock", "consented_at", "consent_version", "purpose", "method", "identity_type"):
        op.drop_column("identity_verifications", column)
    op.alter_column("identity_verifications", "result_metadata", existing_type=postgresql.JSONB(astext_type=sa.Text()), server_default=None, nullable=True)
    for name in ("ck_volunteers_readiness_status", "ck_volunteers_identity_status", "ck_volunteers_verification_status"):
        op.drop_constraint(name, "volunteers", type_="check")
    op.drop_constraint("fk_volunteers_reviewed_by_id_users", "volunteers", type_="foreignkey")
    for column in ("verification_remarks", "reviewed_by_id", "verified_at", "operational_areas", "certifications", "operational_readiness_status", "identity_verification_status"):
        op.drop_column("volunteers", column)
    for name in ("ck_organizations_registration_status", "ck_organizations_identity_status", "ck_organizations_verification_status"):
        op.drop_constraint(name, "organizations", type_="check")
    op.drop_constraint("fk_organizations_reviewed_by_id_users", "organizations", type_="foreignkey")
    for column in ("verification_remarks", "reviewed_by_id", "verified_at", "contact_verified_at", "operational_areas", "registration_authority", "registration_verification_status", "identity_verification_status"):
        op.drop_column("organizations", column)
    op.drop_column("users", "phone_verified_at")
