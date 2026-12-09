"""V0682 82-S2 (F20): why an agent's current suspension was placed.

agents.suspension_source: 'developer' (the cascade of its owner's suspension), 'admin' (an administrator suspended the
agent, one or in bulk) or 'enforcement' (the enforcement policy's top level). Reinstating a developer reinstates only
the agents the cascade suspended; an agent suspended for its own reasons stays suspended. Nullable and not backfilled:
NULL while an agent is not suspended, and for a suspension placed before this release (kept on the owner's
reinstatement; an administrator lifts it on its own).

Revision ID: 0304_agent_suspension_source
Revises: 0303_peer_compliance_checks
"""
from alembic import op
import sqlalchemy as sa

revision = "0304_agent_suspension_source"
down_revision = "0303_peer_compliance_checks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("suspension_source", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("agents", "suspension_source")
