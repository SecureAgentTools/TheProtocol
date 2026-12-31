"""V0691 91-JR: a payment's own row says when, and in which booking, it was booked.

Two columns on teg_transactions, both may be empty: booked_at and booked_txid. A trigger of the database fills them when the row
becomes `completed`: now() and txid_current(), which are the pair that balance_ledger_journal writes for the balance rows of the
same transaction, so a payment and its balance rows meet exactly, also when one balance row stands for several payments (the bulk
way). What a caller writes into the two columns itself is overwritten. No row written before is filled.

Idempotent, as the replay of every migration after 0001 at each start needs (migration_bridge.py): each step looks first and takes
no lock where there is nothing to do. The index is built CONCURRENTLY outside the migration's transaction with the statement
timeout off, as in 0013: the table can be large. A build that was interrupted leaves an invalid index of the same name, which is
dropped and built again.

Way back: an older TEG image never reads the columns, and the trigger goes on filling them.
"""
from alembic import op
from sqlalchemy import text

revision = '0016_booked_when'
down_revision = '0015_cross_teg_source_identity'
branch_labels = None
depends_on = None

FUNCTION = "teg_transaction_booked"
TRIGGER = "trg_teg_transaction_booked"
INDEX = "ix_teg_transactions_booked_txid"

_HAS_COLUMN = ("SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('teg_transactions') AND attname = :c AND NOT attisdropped")

_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION {FUNCTION}() RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.booked_at := NULL;
        NEW.booked_txid := NULL;
        IF NEW.status = 'completed' THEN
            NEW.booked_at := now();
            NEW.booked_txid := txid_current();
        END IF;
    ELSIF NEW.status = 'completed' AND OLD.status IS DISTINCT FROM 'completed' THEN
        NEW.booked_at := now();
        NEW.booked_txid := txid_current();
    ELSE
        NEW.booked_at := OLD.booked_at;
        NEW.booked_txid := OLD.booked_txid;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""


def upgrade():
    bind = op.get_bind()
    for column, kind in (("booked_at", "TIMESTAMPTZ"), ("booked_txid", "BIGINT")):
        if bind.execute(text(_HAS_COLUMN), {"c": column}).first() is None:
            op.execute(f"ALTER TABLE teg_transactions ADD COLUMN IF NOT EXISTS {column} {kind}")
    op.execute(_FUNCTION_SQL)
    if bind.execute(text("SELECT 1 FROM pg_trigger WHERE tgname = :n AND tgrelid = to_regclass('teg_transactions')"),
                    {"n": TRIGGER}).first() is None:
        # every update, not only one of the status: a caller's own values in the two columns are put back
        op.execute(f"CREATE TRIGGER {TRIGGER} BEFORE INSERT OR UPDATE ON teg_transactions FOR EACH ROW EXECUTE FUNCTION {FUNCTION}()")
    with op.get_context().autocommit_block():
        bind = op.get_bind()
        built = bind.execute(text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:n)"), {"n": INDEX}).first()
        if built is not None and built[0]:
            return
        op.execute("SET statement_timeout = 0")
        try:
            if built is not None:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON teg_transactions (booked_txid) WHERE booked_txid IS NOT NULL")
        finally:
            op.execute("RESET statement_timeout")


def downgrade():
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON teg_transactions")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}()")
    op.execute("ALTER TABLE teg_transactions DROP COLUMN IF EXISTS booked_txid")
    op.execute("ALTER TABLE teg_transactions DROP COLUMN IF EXISTS booked_at")
