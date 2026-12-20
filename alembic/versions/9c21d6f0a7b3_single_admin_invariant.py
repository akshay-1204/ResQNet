"""Enforce one permanent ResQNet administrator account.

Revision ID: 9c21d6f0a7b3
Revises: a102b9c4e70
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9c21d6f0a7b3"
down_revision: Union[str, None] = "a102b9c4e70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


INDEX_NAME = "uq_users_single_administrator"


def upgrade() -> None:
    # The normalized predicate also covers direct SQL attempts using a
    # different role casing. It deliberately applies to active and inactive
    # ADMIN rows so disabling/deleting the account cannot permit a second one.
    op.create_index(
        INDEX_NAME,
        "users",
        [sa.text("upper(role)")],
        unique=True,
        postgresql_where=sa.text("upper(role) = 'ADMIN'"),
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="users")
