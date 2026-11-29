"""V0673 73-P6 (DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md section 3.5; sessionlogs2026/orders_v0673/73-P6.md and its amendment): the
organization's signed compliance reports, one row per report its pack's reporting rule had written.

`org_compliance_reports`: append-only (ONE writer, services/pack_report.write_report, run by the report worker; nothing updates a row). A row
names the organization and the pack, the report's number in that pack's sequence (1, 2, ...: unique, so two writers can never write the same
report twice), the interval and the period it covers, the event store's seq the treasury figure was read at (null when the cut was not
measured), the sha256 of the signed report, the whole signed envelope (so the organization downloads exactly what was signed), and when it was
written. The organization page (73-P8) reads each pack's state from it: current, due or overdue. Downgrade drops it.

Revision ID: 0255_org_compliance_reports
Revises: 0254_org_compliance_events
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0255_org_compliance_reports"
down_revision = "0254_org_compliance_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "org_compliance_reports",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.String(255), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pack", sa.String(40), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("interval_days", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("settled_seq", sa.BigInteger(), nullable=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("envelope", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("org_id", "pack", "number", name="uq_org_compliance_reports_number"),
    )
    op.create_index("ix_org_compliance_reports_org_pack_end", "org_compliance_reports", ["org_id", "pack", "period_end"])


def downgrade() -> None:
    op.drop_index("ix_org_compliance_reports_org_pack_end", table_name="org_compliance_reports")
    op.drop_table("org_compliance_reports")
