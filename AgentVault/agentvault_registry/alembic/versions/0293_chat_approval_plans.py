"""V0678 77-P1 (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P1): approval plans, one card for a pinned sequence of acts.

`chat_approval_steps`: one row per step of a plan (an approval row with `is_plan`): its number, label, the sha256 of the act it opens,
whether that act is a production act, its kind (`step`, or `restore`: the act that closes a bracket and stays usable while the plan is
halted and until its expiry plus an hour), its state (`waiting`, `used`, `failed`) and its use, written once by the step's consume
(services/chat_approvals.mark_step_used, one conditional UPDATE). `chat_approvals` gains the plan's own facts: is_plan, plan_ordered,
the halt (plan_halted_at, plan_halted_step), the asker's end of the plan (plan_withdrawn_at), the owner's resumes (plan_resumes, each
a signed statement) and plan_restore_noticed_at (an unused restore step told to the owner once). Every existing row reads is_plan false,
so every single-act approval is unchanged. Nothing moves a unit.

Additive; rolling back drops the table and the seven columns (a plan's steps and halts with them; its row then reads as a single act
with no artifact, which no consume opens). The two-step rule applies as for every additive revision.
Numbered 0293 by the V0678 lanes (said in the work room before building); chained here on V0677's 0282; the V0678 cut re-chains it.

Revision ID: 0293_chat_approval_plans
Revises: 0290_template_acceptance
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0293_chat_approval_plans"
down_revision = "0292_org_workflow_deps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_approval_steps",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("approval_id", sa.String(44), sa.ForeignKey("chat_approvals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("artifact_sha256", sa.String(64), nullable=False),
        sa.Column("production", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("kind", sa.String(16), nullable=False, server_default="step"),
        sa.Column("state", sa.String(16), nullable=False, server_default="waiting"),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by_agent_did", sa.String(255), nullable=True),
        sa.Column("used_by_developer_id", sa.Integer(), nullable=True),
        sa.Column("used_act", sa.String(200), nullable=True),
        sa.Column("used_act_sha256", sa.String(64), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_note", sa.String(500), nullable=True),
        sa.UniqueConstraint("approval_id", "step", name="uq_chat_approval_step"),
        sa.CheckConstraint("kind IN ('step', 'restore')", name="ck_chat_approval_step_kind"),
        sa.CheckConstraint("state IN ('waiting', 'used', 'failed')", name="ck_chat_approval_step_state"),
        sa.CheckConstraint("step BETWEEN 1 AND 12", name="ck_chat_approval_step_number"),
    )
    op.create_index("ix_chat_approval_steps_approval", "chat_approval_steps", ["approval_id"])
    op.add_column("chat_approvals", sa.Column("is_plan", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("chat_approvals", sa.Column("plan_ordered", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("chat_approvals", sa.Column("plan_halted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chat_approvals", sa.Column("plan_halted_step", sa.Integer(), nullable=True))
    op.add_column("chat_approvals", sa.Column("plan_withdrawn_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chat_approvals", sa.Column("plan_resumes", postgresql.JSONB(), nullable=True))
    op.add_column("chat_approvals", sa.Column("plan_restore_noticed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for col in ("plan_restore_noticed_at", "plan_resumes", "plan_withdrawn_at", "plan_halted_step", "plan_halted_at", "plan_ordered", "is_plan"):
        op.drop_column("chat_approvals", col)
    op.drop_index("ix_chat_approval_steps_approval", table_name="chat_approval_steps")
    op.drop_table("chat_approval_steps")
