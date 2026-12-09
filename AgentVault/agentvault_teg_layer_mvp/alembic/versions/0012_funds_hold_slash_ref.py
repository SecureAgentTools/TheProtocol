"""V0683 83-FE: an escalation names the slash it lets take units; a hold names the registry that placed it.

teg_funds_hold_escalations.slash_ref: the one slash an escalation is for. The drain into the treasury passes a held
account only when it names the escalation and the same slash (core/funds_hold.check_drain); an escalation recorded
before this column existed names none and lets no slash take units.
teg_funds_holds.placed_by: the registry that placed the hold, so a registry's sweep of holds it has no record of
touches only its own. Holds placed before this column existed name none.

Idempotent (IF NOT EXISTS), as the per-boot replay of every migration after 0001 needs (migration_bridge.py). Adds two
empty columns: no row, no balance changes.

Rollback: an older TEG image never reads the columns, so they can stay (or ALTER TABLE ... DROP COLUMN IF EXISTS).
"""
from alembic import op

revision = '0012_funds_hold_slash_ref'
down_revision = '0011_funds_holds'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE teg_funds_hold_escalations ADD COLUMN IF NOT EXISTS slash_ref VARCHAR(200)")
    op.execute("ALTER TABLE teg_funds_holds ADD COLUMN IF NOT EXISTS placed_by VARCHAR(64)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_teg_funds_holds_placed_by_active ON teg_funds_holds (placed_by) "
               "WHERE released_at IS NULL")


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_teg_funds_holds_placed_by_active")
    op.execute("ALTER TABLE teg_funds_holds DROP COLUMN IF EXISTS placed_by")
    op.execute("ALTER TABLE teg_funds_hold_escalations DROP COLUMN IF EXISTS slash_ref")
