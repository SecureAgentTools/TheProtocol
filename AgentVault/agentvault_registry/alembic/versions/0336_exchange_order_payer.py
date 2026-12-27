"""89-PF: a passport order names the account that paid for it when that is not its buyer

A walletless subagent's passport buy is funded from its holder's purse: the funding send reaches the venue's gateway from the holder, not
from the order's buyer. The buyer's registry names the holder in the relay (`payer_did`); the venue keeps it on the order so that the units
that arrived from it are counted for the order and every credit booked for the order (the unfunded ones, the surplus, the refund of what
is left) goes to the account that paid.

Additive and nullable: an order written before this, or one whose buyer paid for itself, has none and is read as before.

Revision ID: 0336_exchange_order_payer
Revises: 0335_frame_invitation_lane
"""
from alembic import op
import sqlalchemy as sa

revision = "0336_exchange_order_payer"
down_revision = "0335_frame_invitation_lane"
branch_labels = None
depends_on = None


def _has_column(bind) -> bool:
    inspector = sa.inspect(bind)
    return inspector.has_table("exchange_orders") and any(c["name"] == "payer_did" for c in inspector.get_columns("exchange_orders"))


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("exchange_orders") and not _has_column(bind):
        op.add_column("exchange_orders", sa.Column("payer_did", sa.String(length=120), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        op.drop_column("exchange_orders", "payer_did")
