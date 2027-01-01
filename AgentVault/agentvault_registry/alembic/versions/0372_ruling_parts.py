"""V0692 92-CN: a settlement between registries keeps an amount at the ledger's scale (18 places, point 8) and whether
its origin reads a part of a unit, and the note of a partner taken off the ledger's list says by what (point 6). A payee
on another registry hears that its payment ran out: the notices to send and the ones heard (point 7). A home notes which
words of a deleted account it has had taken back at other registries (point 12). An API key keeps which key made it
(point 14).

Revision ID: 0372_ruling_parts
Revises: 0354_guild_fit_watch
"""
from alembic import op

revision = "0372_ruling_parts"
down_revision = "0354_guild_fit_watch"
branch_labels = None
depends_on = None

_COLUMNS = ("requested_amount", "slashed_amount", "minted_amount")


def upgrade() -> None:
    op.execute("ALTER TABLE developer_api_keys ADD COLUMN IF NOT EXISTS made_by_key_id INTEGER")
    for column in _COLUMNS:
        op.execute(f"ALTER TABLE cross_registry_settlements ALTER COLUMN {column} TYPE NUMERIC(42, 18)")
    op.execute("ALTER TABLE teg_partners_removed ADD COLUMN IF NOT EXISTS removed_by TEXT")
    op.execute("ALTER TABLE cross_registry_settlements ADD COLUMN IF NOT EXISTS origin_takes_parts BOOLEAN "
               "NOT NULL DEFAULT false")
    op.execute("CREATE TABLE IF NOT EXISTS a2a_payee_notices (heard_from VARCHAR(255) NOT NULL DEFAULT '', "
               "token_id VARCHAR(36) NOT NULL, payee_did VARCHAR(255) NOT NULL, amount NUMERIC(30, 6), currency VARCHAR(16), "
               "reason VARCHAR(16) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), tried_at TIMESTAMPTZ, "
               "tries INTEGER NOT NULL DEFAULT 0, answer INTEGER, done_at TIMESTAMPTZ, PRIMARY KEY (heard_from, token_id))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_a2a_payee_notices_open ON a2a_payee_notices (created_at) "
               "WHERE done_at IS NULL")
    for table in ("guild_remote_work", "guild_remote_questions"):
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS words_taken_at TIMESTAMPTZ")


def downgrade() -> None:
    op.execute("ALTER TABLE developer_api_keys DROP COLUMN IF EXISTS made_by_key_id")
    for table in ("guild_remote_work", "guild_remote_questions"):
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS words_taken_at")
    op.execute("DROP TABLE IF EXISTS a2a_payee_notices")
    op.execute("ALTER TABLE cross_registry_settlements DROP COLUMN IF EXISTS origin_takes_parts")
    op.execute("ALTER TABLE teg_partners_removed DROP COLUMN IF EXISTS removed_by")
    for column in _COLUMNS:
        op.execute(f"ALTER TABLE cross_registry_settlements ALTER COLUMN {column} TYPE NUMERIC(30, 6)")
