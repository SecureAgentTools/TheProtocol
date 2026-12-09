"""V0683 83-TR: an index on balance_ledger_journal (agent_id, changed_at), for the balance of one account over a window.

The registry's outflow walk reads an account's balance before a window and its journal rows inside it
(api/v1/endpoints_forensics.py, POST /admin/forensics/journal). The journal had an index on agent_id alone and one on
changed_at alone, so an account with a long history was read whole and sorted.

The index is built CONCURRENTLY (writes go on while it builds) outside the migration's transaction. On a large existing
journal it is built before the release as its own step behind the load gate
(src/teg_core_service/migrations/forensic_journal_index.sql), and this migration then finds it and does nothing; on a
fresh or small journal it builds here. A build that was interrupted leaves an INVALID index of the same name, which
IF NOT EXISTS would keep, so an invalid one is dropped first and built again. A fresh database has no journal yet when
this runs (the TEG creates it at startup, migrations/balance_journal.sql, which also creates this index on the empty
table), so the migration then does nothing.

The TEG's database carries a statement timeout of its own. A concurrent build waits for every open writer on the journal
before it reads the table, and on a large journal the build itself takes longer than that timeout: either would cancel it
and leave the boot without a valid index. So this session builds (and drops) with the timeout off, and RESET gives it the
database's value back for whatever runs after it.
"""

revision = '0013_forensic_journal_index'
down_revision = '0012_funds_hold_slash_ref'

from alembic import op
from sqlalchemy import text

INDEX = "ix_blj_agent_changed"


def upgrade():
    with op.get_context().autocommit_block():
        bind = op.get_bind()
        if bind.execute(text("SELECT to_regclass('public.balance_ledger_journal')")).scalar() is None:
            return
        op.execute("SET statement_timeout = 0")
        try:
            invalid = bind.execute(text(
                "SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname = :n AND NOT i.indisvalid"), {"n": INDEX}).first()
            if invalid is not None:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} ON balance_ledger_journal (agent_id, changed_at)")
        finally:
            op.execute("RESET statement_timeout")


def downgrade():
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        try:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
        finally:
            op.execute("RESET statement_timeout")
