"""V0673 73-P2 (DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md, amendment 2 of 2026-11-22; sessionlogs2026/orders_v0673/73-P2.md): the organization's
compliance decisions, one row per decision a rail made on its pack.

`org_compliance_events`: append-only (ONE writer, services/pack_rules.record_event; nothing updates a row, and only the organization's retention,
73-P4, deletes one, on its audit_log_days, never past the frame's audit cap). A row names the organization, the rule and the pack, the outcome
(would_hold, held, released from 73-P2; would_refuse, refused from 73-P5), the act it decided on (the act's sha256, the approval a hold asked, the
rail), who acted (the paying agent's DID, or developer:<id>), the facts as a small JSON detail, and when. The organization page (73-P8) reads the
open holds and the 30-day counts by rule from it. Downgrade drops it.

Revision ID: 0254_org_compliance_events
Revises: 0253_audit_openings
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0254_org_compliance_events"
down_revision = "0253_audit_openings"
branch_labels = None
depends_on = None

OUTCOMES = ("would_hold", "held", "released", "would_refuse", "refused")


def upgrade() -> None:
    op.create_table(
        "org_compliance_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.String(255), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule", sa.String(32), nullable=False),
        sa.Column("pack", sa.String(40), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("act_sha256", sa.String(64), nullable=True),
        sa.Column("approval_id", sa.String(64), nullable=True),
        sa.Column("rail", sa.String(160), nullable=True),
        sa.Column("actor", sa.String(255), nullable=True),
        sa.Column("detail", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("outcome IN ('" + "', '".join(OUTCOMES) + "')", name="ck_org_compliance_events_outcome"),
    )
    op.create_index("ix_org_compliance_events_org_at", "org_compliance_events", ["org_id", "at"])
    op.create_index("ix_org_compliance_events_org_outcome_at", "org_compliance_events", ["org_id", "outcome", "at"])
    op.create_index("ix_org_compliance_events_approval", "org_compliance_events", ["approval_id"])


def downgrade() -> None:
    op.drop_index("ix_org_compliance_events_approval", table_name="org_compliance_events")
    op.drop_index("ix_org_compliance_events_org_outcome_at", table_name="org_compliance_events")
    op.drop_index("ix_org_compliance_events_org_at", table_name="org_compliance_events")
    op.drop_table("org_compliance_events")
