"""V0678 77-P2 (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P2): amend one unused step of an approval plan by a new decision.

`chat_approval_amendments`: the asking agent asks to replace one WAITING step's act (its sha256, and its label) by another; the
organization's owner or an approver decides it, signed in, with presence where approving asks for it. The decision is a signed
statement of its own that names the plan's decision it amends, the step, the old hash and the new one; the plan's own signed facts
never change (an amendment is a new statement). While an amendment waits, its step opens nothing; approved, the step opens the new
act only; denied, withdrawn or expired, the old one again. One amendment waits per step at a time (a partial unique index).
Nothing moves a unit.

Additive; rolling back drops the table (the amendments' record with it; an amended step keeps the hash it was amended to). The
two-step rule applies as for every additive revision. Numbered 0296 by the V0678 lanes (said in the work room before building);
chained on 77-P1's 0293; the V0678 cut re-chains it.

Revision ID: 0296_chat_approval_amendments
Revises: 0293_chat_approval_plans
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0296_chat_approval_amendments"
down_revision = "0295_workflow_step_test"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_approval_amendments",
        sa.Column("id", sa.String(44), primary_key=True),
        sa.Column("approval_id", sa.String(44), sa.ForeignKey("chat_approvals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("client_ref", sa.String(64), nullable=False),
        sa.Column("asked_by_agent_did", sa.String(255), nullable=False),
        sa.Column("old_label", sa.String(200), nullable=False),
        sa.Column("old_sha256", sa.String(64), nullable=False),
        sa.Column("new_label", sa.String(200), nullable=False),
        sa.Column("new_sha256", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("facts", postgresql.JSONB(), nullable=False),
        sa.Column("facts_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by_developer_id", sa.Integer(), sa.ForeignKey("developers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_by_role", sa.String(16), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("presence_method", sa.String(16), nullable=True),
        sa.Column("decision_note", sa.String(500), nullable=True),
        sa.Column("decision_statement", postgresql.JSONB(), nullable=True),
        sa.UniqueConstraint("approval_id", "client_ref", name="uq_chat_approval_amendment_ref"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'denied', 'withdrawn', 'expired')",
                           name="ck_chat_approval_amendment_status"),
        sa.CheckConstraint("step BETWEEN 1 AND 12", name="ck_chat_approval_amendment_step"),
    )
    op.create_index("ix_chat_approval_amendments_approval", "chat_approval_amendments", ["approval_id"])
    op.create_index("uq_chat_approval_amendment_waiting", "chat_approval_amendments", ["approval_id", "step"], unique=True,
                    postgresql_where=sa.text("status = 'pending'"))


def downgrade() -> None:
    op.drop_index("uq_chat_approval_amendment_waiting", table_name="chat_approval_amendments")
    op.drop_index("ix_chat_approval_amendments_approval", table_name="chat_approval_amendments")
    op.drop_table("chat_approval_amendments")
