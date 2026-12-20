"""Add durable review holds and per-user low-bandwidth preference.

Revision ID: d71a6c4f208e
Revises: 9c21d6f0a7b3
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "d71a6c4f208e"
down_revision: Union[str, None] = "9c21d6f0a7b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("preferences", postgresql.JSONB(astext_type=sa.Text()),
                  server_default=sa.text("'{}'::jsonb"), nullable=False),
    )

    checks = {
        "organizations": (
            ("ck_organizations_verification_status", "verification_status"),
            ("ck_organizations_identity_status", "identity_verification_status"),
            ("ck_organizations_registration_status", "registration_verification_status"),
        ),
        "volunteers": (
            ("ck_volunteers_verification_status", "verification_status"),
            ("ck_volunteers_identity_status", "identity_verification_status"),
        ),
        "identity_verifications": (("ck_identity_verifications_status", "status"),),
    }
    for table, constraints in checks.items():
        for name, column in constraints:
            op.drop_constraint(name, table, type_="check")
            allowed = "'PENDING','UNDER_REVIEW','ON_HOLD','VERIFIED','REJECTED','SUSPENDED'"
            if table == "identity_verifications":
                allowed += ", 'FAILED'"
            op.create_check_constraint(name, table, f"{column} IN ({allowed})")


def downgrade() -> None:
    # Older schemas have no ON_HOLD state. Preserve the review trail and move
    # only the current state back to UNDER_REVIEW before restoring old checks.
    op.execute("UPDATE organizations SET verification_status='UNDER_REVIEW' WHERE verification_status='ON_HOLD'")
    op.execute("UPDATE organizations SET identity_verification_status='UNDER_REVIEW' WHERE identity_verification_status='ON_HOLD'")
    op.execute("UPDATE organizations SET registration_verification_status='UNDER_REVIEW' WHERE registration_verification_status='ON_HOLD'")
    op.execute("UPDATE volunteers SET verification_status='UNDER_REVIEW' WHERE verification_status='ON_HOLD'")
    op.execute("UPDATE volunteers SET identity_verification_status='UNDER_REVIEW' WHERE identity_verification_status='ON_HOLD'")
    op.execute("UPDATE identity_verifications SET status='UNDER_REVIEW' WHERE status='ON_HOLD'")

    old_checks = {
        "organizations": (
            ("ck_organizations_verification_status", "verification_status"),
            ("ck_organizations_identity_status", "identity_verification_status"),
            ("ck_organizations_registration_status", "registration_verification_status"),
        ),
        "volunteers": (
            ("ck_volunteers_verification_status", "verification_status"),
            ("ck_volunteers_identity_status", "identity_verification_status"),
        ),
        "identity_verifications": (("ck_identity_verifications_status", "status"),),
    }
    for table, constraints in old_checks.items():
        for name, column in constraints:
            op.drop_constraint(name, table, type_="check")
            allowed = "'PENDING','UNDER_REVIEW','VERIFIED','REJECTED','SUSPENDED'"
            if table == "identity_verifications":
                allowed += ", 'FAILED'"
            op.create_check_constraint(name, table, f"{column} IN ({allowed})")
    op.drop_column("users", "preferences")
