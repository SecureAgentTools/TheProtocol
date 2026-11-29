"""V0677 77-HB2: agents.last_reached_at, "we reached it", kept apart from last_active_at, "it called us".

DESIGN_2026-11-25_AGENT_REACHABILITY.md, core line 4: two facts, kept apart. Until now the probing worker stamped
last_active_at on a healthy probe, so "it called us" and "we reached it" were one number (EU read 38 agents active for
21 that call). From this revision a healthy probe writes last_reached_at and only an agent's own call writes
last_active_at.

The backfill writes only what is known: an agent whose last probe read healthy was reached at that probe's time
(last_health_at). Nothing is derived from last_active_at, which mixed the two facts. Additive and nullable; the
downgrade drops the column.

Revision ID: 0275_agent_last_reached_at
Revises: 0268_payout_transfer_ties
"""
from alembic import op
from sqlalchemy import text

revision = "0275_agent_last_reached_at"
down_revision = "0268_payout_transfer_ties"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(text("ALTER TABLE agents ADD COLUMN IF NOT EXISTS last_reached_at TIMESTAMP WITH TIME ZONE"))
    bind.execute(text("UPDATE agents SET last_reached_at = last_health_at "
                      "WHERE last_reached_at IS NULL AND last_health = 'healthy' AND last_health_at IS NOT NULL"))


def downgrade() -> None:
    op.get_bind().execute(text("ALTER TABLE agents DROP COLUMN IF EXISTS last_reached_at"))
