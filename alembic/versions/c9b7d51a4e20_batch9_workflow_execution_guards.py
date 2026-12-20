"""Add database idempotency guards for Batch 9 proposal workflows.

Revision ID: c9b7d51a4e20
Revises: b8a13f2c91d0
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c9b7d51a4e20"
down_revision: Union[str, Sequence[str], None] = "b8a13f2c91d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_agent_runs_supervisor_running_request", "agent_runs", ["request_id"],
        unique=True,
        postgresql_where=sa.text("agent_name = 'SUPERVISOR' AND execution_status = 'RUNNING' AND request_id IS NOT NULL"),
    )
    op.create_index("uq_allocations_approval_request", "allocations", ["approval_request_id"],
                    unique=True, postgresql_where=sa.text("approval_request_id IS NOT NULL"))
    op.create_index("uq_approval_requests_workflow", "approval_requests", ["workflow_id"], unique=True)
    op.create_index(
        "uq_approval_requests_active_request_type", "approval_requests", ["request_id", "approval_type"],
        unique=True, postgresql_where=sa.text("decision IN ('PENDING','APPROVED')"),
    )


def downgrade() -> None:
    op.drop_index("uq_approval_requests_active_request_type", table_name="approval_requests")
    op.drop_index("uq_approval_requests_workflow", table_name="approval_requests")
    op.drop_index("uq_allocations_approval_request", table_name="allocations")
    op.drop_index("uq_agent_runs_supervisor_running_request", table_name="agent_runs")
