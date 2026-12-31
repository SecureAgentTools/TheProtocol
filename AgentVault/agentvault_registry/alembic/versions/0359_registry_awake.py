"""V0691 91-SC: a network that was off costs nobody their time.

registry_awake holds one row: the last time this registry was seen running. registry_asleep holds each time it was off long
enough to count (from, until, how many dates moved for it). services/asleep writes both.

Adds only. An earlier image does not look at either table. Whoever goes back to an earlier image and forward again empties
registry_awake first: the days under the earlier image would otherwise count as time off.

Revision ID: 0359_registry_awake
Revises: 0352_bid_change
"""
from alembic import op

revision = "0359_registry_awake"
down_revision = "0352_bid_change"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE IF NOT EXISTS registry_awake (id INTEGER PRIMARY KEY, at TIMESTAMPTZ NOT NULL)")
    op.execute("CREATE TABLE IF NOT EXISTS registry_asleep (id BIGSERIAL PRIMARY KEY, from_at TIMESTAMPTZ NOT NULL, "
               "until_at TIMESTAMPTZ NOT NULL, moved INTEGER NOT NULL DEFAULT 0, "
               "created_at TIMESTAMPTZ NOT NULL DEFAULT now())")


def downgrade() -> None:
    pass
