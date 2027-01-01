"""V0692 92-M2: a memory for agents, in lanes (the tables). All new; no row of today is touched.

Revision ID: 0367_agent_memory
Revises: 0351_work_change
"""
from alembic import op

revision = "0367_agent_memory"
down_revision = "0351_work_change"
branch_labels = None
depends_on = None

_ACCOUNT = "account_id INTEGER NOT NULL REFERENCES developers(id) ON DELETE CASCADE"
_LANE = "lane_id VARCHAR(40) NOT NULL REFERENCES memory_lanes(id) ON DELETE CASCADE"
_NOW = "TIMESTAMPTZ NOT NULL DEFAULT now()"
_FALSE = "BOOLEAN NOT NULL DEFAULT false"

TABLES = (
    f"""CREATE TABLE IF NOT EXISTS memory_lanes (id VARCHAR(40) PRIMARY KEY, {_ACCOUNT}, name VARCHAR(120) NOT NULL,
        agent_did VARCHAR(255), role VARCHAR(40), rules JSONB, created_at {_NOW},
        CONSTRAINT uq_memory_lane_name UNIQUE (account_id, name))""",
    f"""CREATE TABLE IF NOT EXISTS memory_entries (id BIGSERIAL PRIMARY KEY, {_ACCOUNT}, {_LANE}, kind VARCHAR(10) NOT NULL,
        title VARCHAR(200), body TEXT, author VARCHAR(255) NOT NULL, role VARCHAR(40), source VARCHAR(200), source_line VARCHAR(36),
        copied {_FALSE}, rests_on JSONB, version INTEGER NOT NULL DEFAULT 1, status VARCHAR(8) NOT NULL, finished {_FALSE}, marks JSONB,
        confirmed_by VARCHAR(255), confirmed_at TIMESTAMPTZ, replaces BIGINT, expires_at TIMESTAMPTZ, number BIGINT NOT NULL,
        created_at {_NOW}, updated_at {_NOW}, written_at {_NOW})""",
    "CREATE INDEX IF NOT EXISTS ix_memory_entries_lane ON memory_entries (lane_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_memory_entries_number ON memory_entries (account_id, number)",
    """CREATE TABLE IF NOT EXISTS memory_versions (entry_id BIGINT NOT NULL REFERENCES memory_entries(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, title VARCHAR(200), body TEXT, author VARCHAR(255) NOT NULL, changed_at TIMESTAMPTZ NOT NULL,
        source VARCHAR(200), source_line VARCHAR(36), copied BOOLEAN NOT NULL DEFAULT false, rests_on JSONB, marks JSONB,
        confirmed_by VARCHAR(255), confirmed_at TIMESTAMPTZ, taken_back BOOLEAN NOT NULL DEFAULT false, PRIMARY KEY (entry_id, version))""",
    f"""CREATE TABLE IF NOT EXISTS memory_rights (id BIGSERIAL PRIMARY KEY, {_ACCOUNT}, {_LANE}, agent_did VARCHAR(255) NOT NULL,
        can_read {_FALSE}, can_add {_FALSE}, can_change {_FALSE}, confirms JSONB, until TIMESTAMPTZ, yes_until TIMESTAMPTZ, given_at {_NOW},
        revoked_at TIMESTAMPTZ, number BIGINT NOT NULL)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_memory_right_open ON memory_rights (lane_id, agent_did) WHERE revoked_at IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_memory_rights_agent ON memory_rights (account_id, agent_did)",
    """CREATE TABLE IF NOT EXISTS memory_counters (account_id INTEGER PRIMARY KEY REFERENCES developers(id) ON DELETE CASCADE,
        n BIGINT NOT NULL DEFAULT 0)""",
    f"""CREATE TABLE IF NOT EXISTS memory_writes (id BIGSERIAL PRIMARY KEY, {_ACCOUNT}, actor VARCHAR(255) NOT NULL, at {_NOW},
        entry_id BIGINT, idem_key VARCHAR(100), asked VARCHAR(64))""",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_memory_write_key ON memory_writes (account_id, actor, idem_key) WHERE idem_key IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_memory_writes_day ON memory_writes (account_id, actor, at)",
    f"""CREATE TABLE IF NOT EXISTS memory_reads (id BIGSERIAL PRIMARY KEY, {_ACCOUNT},
        lane_id VARCHAR(40) REFERENCES memory_lanes(id) ON DELETE SET NULL, entry_id BIGINT, reader VARCHAR(255) NOT NULL,
        as_admin {_FALSE}, names_only {_FALSE}, at {_NOW})""",
    "CREATE INDEX IF NOT EXISTS ix_memory_reads_entry ON memory_reads (entry_id, at)",
    "CREATE INDEX IF NOT EXISTS ix_memory_reads_admin ON memory_reads (account_id, at) WHERE as_admin",
    f"""CREATE TABLE IF NOT EXISTS memory_foreign_runs (agent_did VARCHAR(255) NOT NULL, run VARCHAR(32) NOT NULL,
        message_id VARCHAR(36) NOT NULL, own {_FALSE}, at TIMESTAMPTZ NOT NULL, PRIMARY KEY (agent_did, run, message_id))""",
    "CREATE INDEX IF NOT EXISTS ix_memory_runs ON memory_foreign_runs (agent_did, run)",
    "CREATE INDEX IF NOT EXISTS ix_memory_runs_line ON memory_foreign_runs (message_id)",
    "CREATE INDEX IF NOT EXISTS ix_memory_runs_at ON memory_foreign_runs (at)",
    f"""CREATE TABLE IF NOT EXISTS memory_gone ({_ACCOUNT}, entry_id BIGINT NOT NULL, number BIGINT NOT NULL,
        readers JSONB NOT NULL, PRIMARY KEY (account_id, entry_id))""",
    """CREATE TABLE IF NOT EXISTS memory_scans (agent_did VARCHAR(255) NOT NULL, conversation_id VARCHAR(36) NOT NULL,
        upto TIMESTAMPTZ NOT NULL, PRIMARY KEY (agent_did, conversation_id))""",
)
NAMES = ("memory_gone", "memory_scans", "memory_foreign_runs", "memory_reads", "memory_writes", "memory_counters", "memory_rights", "memory_versions",
         "memory_entries", "memory_lanes")


def upgrade() -> None:
    for statement in TABLES:
        op.execute(statement)


def downgrade() -> None:
    for name in NAMES:
        op.execute(f"DROP TABLE IF EXISTS {name}")
