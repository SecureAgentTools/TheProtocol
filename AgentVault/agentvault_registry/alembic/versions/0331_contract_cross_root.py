"""V0688 87-TC: contracts with a provider whose home is a frame of a partner root.

- contracts.cross_root: the treaty a contract was accepted under, {home_root, host_root, treaty, governing_policy}, written by the accept that kept
  room for its milestones on the provider's ledger (services/contract_cross_root); NULL on every other contract and on every row written before.

Adds only. The downgrade keeps the column on purpose (as 0324's and 0325's do): an older image ignores it, and it is the only record under which
treaty a contract was accepted.

Revision ID: 0331_contract_cross_root
Revises: 0330_fx_route_hop_claims
"""
from alembic import op

revision = "0331_contract_cross_root"
down_revision = "0330_fx_route_hop_claims"   # re-pointed by the V0688 cut (it was 0325 before 0326-0330 landed)
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS cross_root JSONB NULL;")


def downgrade() -> None:
    """Keeps the column on purpose (see the module docstring)."""
