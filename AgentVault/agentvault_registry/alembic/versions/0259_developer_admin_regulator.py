"""V0675 75-RO (order gwo_42098e75b0f77d6697f66e29): the narrow admin flag of a regulator frame's officials.

`developers.admin_regulator` (false for every existing account): it opens exactly the regulator acts behind an admin gate (the issued list,
deliver again, withdraw, the held list), never platform admin (security.require_admin_flag_any("admin_regulator", "admin_platform")).

Revision ID: 0259_developer_admin_regulator
Revises: 0258_chat_approval_developer
"""
from alembic import op
import sqlalchemy as sa

revision = "0259_developer_admin_regulator"
down_revision = "0258_chat_approval_developer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("developers", sa.Column("admin_regulator", sa.Boolean(), server_default=sa.text("false"), nullable=False))


def downgrade() -> None:
    op.drop_column("developers", "admin_regulator")
