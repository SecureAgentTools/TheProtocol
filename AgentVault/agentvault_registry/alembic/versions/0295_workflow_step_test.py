"""V0677 77-WF3 (order gwo_e7511cd444b18366892c6324; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF3): a step of an organization's run
names its agreed test.

`agent_workflow_steps.test`: the step's agreement (theprotocol.acceptance/1) as written, JSONB; NULL for a step that names none, as every
step written before this part did. The step's order is posted with it through the organization's door (A10's hook records it on the order
before the escrow); nothing is written into existing rows.

This revision revises both heads the merge of 77-A10 into 77-WF2 left (0290 and 0292), so the tree has one head again (session-lead,
work room seq 2680: the cut rechains every V0678 migration into one line, tuples included).

Revision ID: 0295_workflow_step_test
Revises: 0290_template_acceptance, 0292_org_workflow_deps
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0295_workflow_step_test"
down_revision = "0294_backlog_schedule"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_workflow_steps", sa.Column("test", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_workflow_steps", "test")
