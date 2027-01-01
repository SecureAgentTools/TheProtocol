"""V0692 92-FN: an owner's switch "Tell me when a task fits [agent]" (services/guild_fit_watch). One new table; no row of today is touched.

Revision ID: 0354_guild_fit_watch
Revises: 0371_fx_arrivals
"""
from alembic import op

revision = "0354_guild_fit_watch"
down_revision = "0371_fx_arrivals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS guild_fit_watch (
        agent_did VARCHAR(255) PRIMARY KEY,
        developer_id INTEGER NOT NULL REFERENCES developers(id) ON DELETE CASCADE,
        min_amount NUMERIC(28,8),
        since TIMESTAMPTZ NOT NULL DEFAULT now(),
        day DATE,
        told INTEGER NOT NULL DEFAULT 0,
        held JSONB NOT NULL DEFAULT '[]'::jsonb,
        summed_on DATE)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS guild_fit_watch")
