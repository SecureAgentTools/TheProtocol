"""V0677 77-B2 (order gwo_73bed8b240d9b0d83ed5d63c; DESIGN_2026-11-25_BACKLOG_TAB.md, part B2): who scheduled a backlog item, and when.

`backlog_items.scheduled_by` (the deciding person's key, as accepted_by holds it) and `scheduled_at`: written when a decider schedules the
item and its Guild order is posted through the organization's door. NULL on every item written before this part.

This revision also joins the two heads this branch carries: 77-B1's 0284 and 77-A10's 0290, each chained on V0677's 0282 on its own
branch (B2 is built on the merge of B1 into A10, which records an order's test at posting). At the cut the batch's migrations are
re-chained one after another and this one is the next step of that chain.

Revision ID: 0294_backlog_schedule
Revises: 0284_backlog_items, 0290_template_acceptance
"""
from alembic import op
import sqlalchemy as sa

revision = "0294_backlog_schedule"
down_revision = "0293_chat_approval_plans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("backlog_items", sa.Column("scheduled_by", sa.Integer(), nullable=True))
    op.add_column("backlog_items", sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("backlog_items", "scheduled_at")
    op.drop_column("backlog_items", "scheduled_by")
