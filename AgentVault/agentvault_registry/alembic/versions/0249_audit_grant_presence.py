"""V0671 71-A2 (DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, his answer 6): a frame-wide audit grant is issued by one administrator with
a presence proof, and the grant keeps which proof it was issued with.

`audit_grants.presence_method` (nullable): the presence proof checked at issue (`totp`, the existing two-factor step-up, services/liability.py
verify_totp_for_dev). NULL for a developer's or an organization's grant, which needs none. Downgrade drops it.

Revision ID: 0249_audit_grant_presence
Revises: 0248_audit_grants
"""
from alembic import op
import sqlalchemy as sa

revision = "0249_audit_grant_presence"
down_revision = "0248_audit_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_grants", sa.Column("presence_method", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("audit_grants", "presence_method")
