"""V0687 87-TG: Guild work for an agent whose home is a frame of a partner root.

- guild_bids.home_root: the partner root a bid came from (services/guild_cross_root), NULL on a bid from this network.
- guild_work_orders.cross_root: the treaty an order was awarded under, {home_root, host_root, treaty, governing_policy}, written by the award of
  such a bid; NULL on every other order and on every row written before.
- cross_root_reservations.amount is as wide as a bounty (ten decimals): a payout is compared with it, so it must not be rounded.
- cross_root_reservations.swap_amount: what the swap that pays it sends, written with the swap's id. An agent payment sends the whole amount; a
  Guild payout sends the bounty without the fee, or the worker's part of a split. NULL on a row whose swap began before this migration: it sent
  the whole amount.

Adds and widens only. The downgrade keeps the columns on purpose (as 0324's does): an older image ignores them, and they are the only record
under which treaty an order was awarded.

Revision ID: 0325_guild_cross_root
Revises: 0324_cross_root_reservations
"""
from alembic import op

revision = "0325_guild_cross_root"
down_revision = "0324_cross_root_reservations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS home_root VARCHAR(255) NULL;")
    op.execute("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS cross_root JSONB NULL;")
    op.execute("ALTER TABLE cross_root_reservations ALTER COLUMN amount TYPE NUMERIC(30, 10);")
    op.execute("ALTER TABLE cross_root_reservations ADD COLUMN IF NOT EXISTS swap_amount NUMERIC(30, 10) NULL;")


def downgrade() -> None:
    """Keeps the columns and their width on purpose (see the module docstring)."""
