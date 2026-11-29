"""V0677 77-S1 (the seam, part 1): the transfer that paid a worker on another registry.

guild_work_orders.payout_transfer_id and contract_milestones.payout_transfer_id: the cross-registry transfer that paid the
worker's share on another registry (the transfer id, swap id or route id the poster's own
POST /api/v1/teg/cross-registry-transfer answered), set where that answer is read (routers/guild.py _verify and
_dispute_payout, routers/org_commission.py's held-payout replay, services/contract_settlement.drive_release) through
services/payout_ties. NULL for a local payout and for every payout made before this migration. Each with a partial index
(the column is NULL on most rows). Additive and idempotent (ADD COLUMN / CREATE INDEX IF NOT EXISTS); the downgrade
drops the two columns and their indexes. The two-step rule applies: downgrade first from an image that has it, then the
older image.

Revision ID: 0268_payout_transfer_ties
Revises: 0267_chat_seat_heard_at
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0268_payout_transfer_ties"
down_revision: Union[str, None] = "0267_chat_seat_heard_at"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table, index): the transfer that paid a worker on another registry
_TIES = (("guild_work_orders", "ix_gwo_payout_transfer_id"), ("contract_milestones", "ix_ctm_payout_transfer_id"))


def upgrade() -> None:
    bind = op.get_bind()
    for table, index in _TIES:
        bind.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS payout_transfer_id VARCHAR(160)"))
        bind.execute(text(f"CREATE INDEX IF NOT EXISTS {index} ON {table} (payout_transfer_id) "
                          "WHERE payout_transfer_id IS NOT NULL"))


def downgrade() -> None:
    bind = op.get_bind()
    for table, index in _TIES:
        bind.execute(text(f"DROP INDEX IF EXISTS {index}"))
        bind.execute(text(f"ALTER TABLE {table} DROP COLUMN IF EXISTS payout_transfer_id"))
