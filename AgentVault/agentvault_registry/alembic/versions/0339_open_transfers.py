"""0339: the sends that are out (V0690 90-HS)

One table: a two-phase send of this registry writes its row before it leaves and removes it when it knows how the send ended. A row that
stays is a send whose answer nobody has; background_tasks/open_transfer_sweeper asks the ledger's record what became of it and ends it.

The sends that were out when this runs are read in here, once: an answer "not known" that an earlier version kept under its key names its
send ("repeat"). Those rows hold no receiver, amount or message (the sweep asks the ledger's record for them) and nothing the spend gate
counted (that version did not keep it; it stays counted).

Revision ID: 0339_open_transfers
Revises: 0346_challenge_open_seconds
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0339_open_transfers"
down_revision = "0346_challenge_open_seconds"
branch_labels = None
depends_on = None

_EARLIER = """
INSERT INTO open_transfers (transfer_id, rail, payer_did, send, key_scope, key_slot, key_hash, sent_at, ends_at)
SELECT payload->'repeat'->>'transfer_id', '2pc', payload->'repeat'->>'payer', payload->'repeat', scope, idem_key, body_hash, created_at,
       COALESCE((payload->'repeat'->>'expires_at')::timestamptz, now() + interval '5 minutes')
  FROM idempotency_kept
 WHERE state = 'error' AND expires_at > now() AND scope = 'teg.cross-registry-transfer'
   AND payload->'repeat'->>'transfer_id' IS NOT NULL AND payload->'repeat'->>'payer' IS NOT NULL
ON CONFLICT (transfer_id) DO NOTHING
"""


def upgrade() -> None:
    op.create_table(
        "open_transfers",
        sa.Column("transfer_id", sa.String(36), primary_key=True),
        sa.Column("rail", sa.String(16), nullable=False),
        sa.Column("payer_did", sa.String(255), nullable=False),
        sa.Column("actor_did", sa.String(255), nullable=True),
        sa.Column("receiver_did", sa.String(255), nullable=True),
        sa.Column("amount", sa.String(80), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("send", postgresql.JSONB(), nullable=False),
        sa.Column("taken", postgresql.JSONB(), nullable=True),
        sa.Column("key_scope", sa.String(64), nullable=True),
        sa.Column("key_slot", sa.String(255), nullable=True),
        sa.Column("key_cache", sa.Text(), nullable=True),
        sa.Column("key_hash", sa.String(64), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("said", sa.String(32), nullable=True),
    )
    op.create_index("ix_open_transfers_sent_at", "open_transfers", ["sent_at"])
    op.create_index("ix_open_transfers_key", "open_transfers", ["key_scope", "key_slot"])
    op.execute(_EARLIER)


def downgrade() -> None:
    op.drop_index("ix_open_transfers_key", table_name="open_transfers")
    op.drop_index("ix_open_transfers_sent_at", table_name="open_transfers")
    op.drop_table("open_transfers")
