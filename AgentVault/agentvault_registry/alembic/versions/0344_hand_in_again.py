"""V0690 90-HA: hand in again after a failed test.

On an order's row and on a contract part's row: again_until (the worker may hand in again while it lies ahead),
delivery_no (the number of the delivery that stands) and first_submitted_at (when the first one came; "on time" reads it).
work_deliveries keeps each delivery that a newer one replaced (rail, work, part, number; services/hand_again.py).

Adds only: delivery_no defaults to 1, so an earlier image goes on writing these rows as before. A delivery that stands
now counts as the first. The downgrade keeps everything (as 0342's does): an earlier image ignores it.

Revision ID: 0344_hand_in_again
Revises: 0342_chat_erase
"""
from alembic import op

revision = "0344_hand_in_again"
down_revision = "0342_chat_erase"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("guild_work_orders", "contract_milestones"):
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS again_until TIMESTAMPTZ")
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS delivery_no INTEGER NOT NULL DEFAULT 1")
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS first_submitted_at TIMESTAMPTZ")
        op.execute(f"UPDATE {table} SET first_submitted_at = submitted_at WHERE first_submitted_at IS NULL AND submitted_at IS NOT NULL")
    op.execute("CREATE TABLE IF NOT EXISTS work_deliveries ("
               "rail VARCHAR(24) NOT NULL, work VARCHAR(80) NOT NULL, part INTEGER NOT NULL DEFAULT 0, number INTEGER NOT NULL, "
               "submitted_at TIMESTAMPTZ, content JSONB, digest VARCHAR(80), "
               "PRIMARY KEY (rail, work, part, number))")


def downgrade() -> None:
    pass
