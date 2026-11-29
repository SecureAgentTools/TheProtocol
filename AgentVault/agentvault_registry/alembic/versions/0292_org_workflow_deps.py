"""V0677 77-WF2 (order gwo_ade2448351acdc5b834ff793; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF2): a step of an
organization's run names what it depends on, takes attempts, and can be skipped.

`agent_workflow_steps.depends_on`: the step keys this step waits for, as written (JSONB list); NULL for a step that names none, which
waits for the step before it, as every step written before this part did. `attempt`: which try at the step its next post is (1 unless
posted again; the organization door's key carries it, services/workflows.door_key). `skipped_at` and `skipped_by`: a step skipped by an
act; its receipt is over the skip, not an output. Nothing is written into existing rows but the attempt's default.

Revision ID: 0292_org_workflow_deps
Revises: 0291_org_workflows
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0292_org_workflow_deps"
down_revision = "0291_org_workflows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_workflow_steps", sa.Column("depends_on", postgresql.JSONB(), nullable=True))
    op.add_column("agent_workflow_steps", sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("agent_workflow_steps", sa.Column("skipped_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_workflow_steps", sa.Column("skipped_by", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_workflow_steps", "skipped_by")
    op.drop_column("agent_workflow_steps", "skipped_at")
    op.drop_column("agent_workflow_steps", "attempt")
    op.drop_column("agent_workflow_steps", "depends_on")
