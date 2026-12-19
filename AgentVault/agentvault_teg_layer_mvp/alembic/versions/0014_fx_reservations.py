"""V0686 86-TX: fx_reservations, the room a partner root's frame holds in its cap for a payout it has promised.

core/fx_reservations keeps one row per payout: who asked, for which act and payee, the most it moves here, the move that
took it and when it was closed. Whether the payout ran is read from teg_transactions by the move's key, never kept here.
Idempotent (IF NOT EXISTS), as the per-boot replay of every migration after 0001 needs (migration_bridge.py).

Rollback: an older TEG image never reads the table, so it can stay (or DROP TABLE fx_reservations). While a partner's
payouts are open, the older image counts no room as held for them.
"""
from alembic import op

revision = '0014_fx_reservations'
down_revision = '0013_forensic_journal_index'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE TABLE IF NOT EXISTS fx_reservations ("
               "peer_trust_domain VARCHAR(255) NOT NULL, "
               "reservation_id VARCHAR(64) NOT NULL, "
               "act VARCHAR(32) NOT NULL, "
               "payee_did VARCHAR(255) NOT NULL, "
               "amount NUMERIC(36, 18) NOT NULL CONSTRAINT ck_fx_reservations_amount CHECK (amount > 0), "
               "placed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(), "
               "taken_key VARCHAR(128), "
               "taken_at TIMESTAMP WITH TIME ZONE, "
               "closed_at TIMESTAMP WITH TIME ZONE, "
               "close_reason VARCHAR(240), "
               "PRIMARY KEY (peer_trust_domain, reservation_id))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_fx_reservations_open ON fx_reservations (peer_trust_domain) "
               "WHERE closed_at IS NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_fx_reservations_taken ON fx_reservations (taken_key)")


def downgrade():
    op.execute("DROP TABLE IF EXISTS fx_reservations")
