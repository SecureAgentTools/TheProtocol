"""V0678 78-CF (the join of 77-WF1 and 77-H1): an organization's run started by a hand keeps the permit it was started under.

`agent_workflows.commissioner_permit_id`: the agent_capability_tokens id of the permit a hand presented at the run's first advance
(X-Capability-Token), NULL for a run a full commissioner started, as every run before this part was. Never the token itself: the
run keeps the id, and every step's post reads the permit again by id (routers/org_commission.commission_post,
services/org_door_permits.resolve_id): `post` for this run, its limits, and a permit revoked or expired refuses the post and the step
parks. Nothing is written into existing rows.

This revision revises both heads the merge of 77-H1 into 77-WF4 left (0283 and 0295), so the tree has one head again (the cut rechains
every V0678 migration into one line, tuples included).

Revision ID: 0299_workflow_run_permit
Revises: 0283_org_door_permit_uses, 0295_workflow_step_test
"""
from alembic import op
import sqlalchemy as sa

revision = "0299_workflow_run_permit"
down_revision = "0298_chat_hand_seats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_workflows", sa.Column("commissioner_permit_id", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_workflows", "commissioner_permit_id")
