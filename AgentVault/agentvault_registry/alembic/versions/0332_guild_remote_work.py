"""V0688 88-TD part 1: what a registry relayed for its own agents on another registry's Guild board.

guild_remote_work: one row per (order, hosting registry, bidding agent), written when the hosting registry ACCEPTED the bid this registry relayed for the agent
(routers/guild.py, the cross-registry proxy). It is how the console of the agent's own registry finds the order again once it is awarded, and hands in the work
through the same proxy: the order is on the other registry, and nothing here said which it was. Nothing secret is stored: the order id, the registry's address
and name, the bidding agent, its price, and the order's title (at most 200 characters), as the board showed them.

Adds a table only. The downgrade keeps it on purpose (as 0325's keeps its columns): an older image ignores it, and it is the only record at this registry of
which orders its agents bid on elsewhere.

Revision ID: 0332_guild_remote_work
Revises: 0331_contract_cross_root
"""
from alembic import op

revision = "0332_guild_remote_work"
down_revision = "0331_contract_cross_root"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS guild_remote_work ("
        "id BIGSERIAL PRIMARY KEY, "
        "order_id VARCHAR(40) NOT NULL, "
        "host_key VARCHAR(255) NOT NULL, "          # the hosting registry's hostname, lower case: the same registry however its address is written
        "host_registry VARCHAR(500) NOT NULL, "     # the address the bid was relayed to
        "host_name VARCHAR(200) NULL, "
        "partner BOOLEAN NOT NULL DEFAULT FALSE, "  # the hosting registry is of another network
        "bidder_did VARCHAR(255) NOT NULL, "
        "price NUMERIC(30, 10) NULL, "
        "title VARCHAR(200) NULL, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_guild_remote_work UNIQUE (order_id, host_key, bidder_did))"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_guild_remote_work_bidder ON guild_remote_work (bidder_did)")


def downgrade() -> None:
    """Keeps the table on purpose (see the module docstring)."""
