"""V0688 88-LN: a purchase of a pipeline template is recorded before it is paid, so the record has a state.

pipeline_purchases gains `status`: 'pending' for a purchase that is recorded and whose payment is not confirmed, 'done' for the others. Every
row that stands in the table is a purchase that was paid or free, so the column is born 'done' for all of them. The purchase route writes the
record 'pending' first (with the price asked), pays under its key, and sets 'done' when the payment is confirmed; a retry after a lost answer
finishes from the record and does not ask the buyer's spend policy a second time. A pending record unlocks nothing.

The downgrade removes the column. Rows still 'pending' are removed with it: an older image writes its record only after the payment, so a
purchase it finds without a record is one it asks for again, and the ledger's own key replays what was paid.

Revision ID: 0329_pipeline_purchase_status
Revises: 0328_agent_names_rule
"""
from alembic import op

revision = "0329_pipeline_purchase_status"
down_revision = "0328_agent_names_rule"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.pipeline_purchases ADD COLUMN IF NOT EXISTS status character varying(16) NOT NULL DEFAULT 'done'")
    op.execute("ALTER TABLE public.pipeline_purchases DROP CONSTRAINT IF EXISTS pipeline_purchases_status_check")
    op.execute("ALTER TABLE public.pipeline_purchases ADD CONSTRAINT pipeline_purchases_status_check CHECK (status IN ('pending', 'done'))")


def downgrade() -> None:
    op.execute("DELETE FROM public.pipeline_purchases WHERE status = 'pending'")
    op.execute("ALTER TABLE public.pipeline_purchases DROP CONSTRAINT IF EXISTS pipeline_purchases_status_check")
    op.execute("ALTER TABLE public.pipeline_purchases DROP COLUMN IF EXISTS status")
