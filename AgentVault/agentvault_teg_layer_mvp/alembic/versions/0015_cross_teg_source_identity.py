"""V0690 90-HS: cross_teg_transfers.source_identity, the verified identity of the ledger that prepared an incoming transfer.

The paid side keeps it at the prepare. Only that ledger may later end the record for good (POST /cross-teg/never/{id}), also
when it is no longer a partner and could not be matched by a partner entry. A record without it (made by an older release) is
matched by the partner entry or the operator's name. Idempotent (IF NOT EXISTS), as the per-boot replay of every migration
after 0001 needs (migration_bridge.py).

Rollback: an older TEG image never reads the column, so it can stay (or ALTER TABLE cross_teg_transfers DROP COLUMN
source_identity).
"""
from alembic import op

revision = '0015_cross_teg_source_identity'
down_revision = '0014_fx_reservations'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE cross_teg_transfers ADD COLUMN IF NOT EXISTS source_identity VARCHAR(255)")


def downgrade():
    op.execute("ALTER TABLE cross_teg_transfers DROP COLUMN IF EXISTS source_identity")
