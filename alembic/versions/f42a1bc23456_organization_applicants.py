"""Associate organization applicants with their submitted organization."""
from alembic import op
import sqlalchemy as sa

revision = "f42a1bc23456"
down_revision = "d123d22b32f2"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("organization_applicants",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False, unique=True))

def downgrade():
    op.drop_table("organization_applicants")
