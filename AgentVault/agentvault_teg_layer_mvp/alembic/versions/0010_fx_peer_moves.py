"""V0682 82-S1 (D32 B): fx_peer_moves, the peer frame behind each FX move on this TEG.

core/fx_peers caps each named FX peer's moves out of this TEG's reserve per 24 hours, counted from the ledger: this table
names the frame that asked for each move by the move's key (fx/move's fxref:<key>); the amount and the state stay in
teg_transactions. One row per key (the last attempt's frame and time). Idempotent (IF NOT EXISTS), as the per-boot replay
of every migration after 0001 needs (migration_bridge.py).

Rollback: an older TEG image never reads the table, so it can stay (or DROP TABLE fx_peer_moves).
"""
from alembic import op

revision = '0010_fx_peer_moves'
down_revision = '0009_dispute_withdrawn'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE TABLE IF NOT EXISTS fx_peer_moves ("
               "idempotency_key VARCHAR(128) PRIMARY KEY, "
               "peer_trust_domain VARCHAR(255) NOT NULL, "
               "moved_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now())")
    op.execute("CREATE INDEX IF NOT EXISTS ix_fx_peer_moves_peer_moved_at ON fx_peer_moves (peer_trust_domain, moved_at)")


def downgrade():
    op.execute("DROP TABLE IF EXISTS fx_peer_moves")
