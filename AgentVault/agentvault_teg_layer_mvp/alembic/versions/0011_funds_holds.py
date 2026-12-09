"""V0682 82-FH: the funds hold's three tables on this TEG (core/funds_hold).

teg_funds_holds holds each hold (the whole account when amount is empty) and its release; teg_funds_hold_escalations each
escalation the registry records on a hold, with the most the drain into the treasury may take through it and how much it
has; teg_funds_hold_backstop each balance update the database check would refuse, written in shadow. The check itself (a
trigger on agent_teg_profiles) is written at boot for the TEG's mode (core/funds_hold.apply_backstop), not here: a mode
change must reach it without a migration. Idempotent (IF NOT EXISTS), as the per-boot replay of every migration after 0001
needs (migration_bridge.py). Creates the tables only: no row, no balance changes.

Rollback: an older TEG image never reads the tables and never installs the trigger; drop the trigger first if it is
there (DROP TRIGGER IF EXISTS trg_teg_funds_hold_guard ON agent_teg_profiles), then the tables can stay or be dropped.
"""
from alembic import op

revision = '0011_funds_holds'
down_revision = '0010_fx_peer_moves'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "CREATE TABLE IF NOT EXISTS teg_funds_holds ("
        "hold_id VARCHAR(40) PRIMARY KEY, "
        "agent_id VARCHAR(255) NOT NULL, "
        "amount NUMERIC(36, 18), "
        "source VARCHAR(16) NOT NULL, "
        "mode VARCHAR(8) NOT NULL, "
        "act_id VARCHAR(64) NOT NULL UNIQUE, "
        "placed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(), "
        "expires_at TIMESTAMP WITH TIME ZONE NOT NULL, "
        "renewed_at TIMESTAMP WITH TIME ZONE, "
        "renew_act_id VARCHAR(64), "
        "released_at TIMESTAMP WITH TIME ZONE, "
        "release_reason VARCHAR(16), "
        "release_act_id VARCHAR(64), "
        "CONSTRAINT ck_teg_funds_holds_amount CHECK (amount IS NULL OR amount > 0), "
        "CONSTRAINT ck_teg_funds_holds_mode CHECK (mode IN ('shadow', 'enforce')), "
        "CONSTRAINT ck_teg_funds_holds_source CHECK (source IN ('admin', 'claim', 'alarm', 'regulator')))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_teg_funds_holds_active_agent ON teg_funds_holds (agent_id) "
               "WHERE released_at IS NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_teg_funds_holds_agent_placed ON teg_funds_holds (agent_id, placed_at)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS teg_funds_hold_escalations ("
        "escalation_id VARCHAR(64) PRIMARY KEY, "
        "hold_id VARCHAR(40) NOT NULL REFERENCES teg_funds_holds (hold_id), "
        "agent_id VARCHAR(255) NOT NULL, "
        "max_amount NUMERIC(36, 18) NOT NULL, "
        "used_amount NUMERIC(36, 18) NOT NULL DEFAULT 0, "
        "act_id VARCHAR(64), "
        "created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(), "
        "CONSTRAINT ck_teg_funds_hold_escalations_max CHECK (max_amount > 0), "
        "CONSTRAINT ck_teg_funds_hold_escalations_used CHECK (used_amount >= 0 AND used_amount <= max_amount))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_teg_funds_hold_escalations_hold ON teg_funds_hold_escalations (hold_id)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS teg_funds_hold_backstop ("
        "id SERIAL PRIMARY KEY, "
        "agent_id VARCHAR(255) NOT NULL, "
        "hold_ids TEXT NOT NULL, "
        "debit NUMERIC(36, 18) NOT NULL, "
        "entry_type VARCHAR(48), "
        "mark VARCHAR(80), "
        "decision VARCHAR(16) NOT NULL, "
        "at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now())")
    op.execute("CREATE INDEX IF NOT EXISTS ix_teg_funds_hold_backstop_at ON teg_funds_hold_backstop (at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_teg_funds_hold_backstop_agent ON teg_funds_hold_backstop (agent_id)")


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_teg_funds_hold_guard ON agent_teg_profiles")
    op.execute("DROP FUNCTION IF EXISTS teg_funds_hold_guard()")
    op.execute("DROP TABLE IF EXISTS teg_funds_hold_backstop")
    op.execute("DROP TABLE IF EXISTS teg_funds_hold_escalations")
    op.execute("DROP TABLE IF EXISTS teg_funds_holds")
