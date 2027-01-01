"""V0692 92-SP2: what an owner's sessions are at, for 24 hours (the tables). All new; no row of today is touched.

Revision ID: 0368_agent_sessions
Revises: 0367_agent_memory
"""
from alembic import op

revision = "0368_agent_sessions"
down_revision = "0367_agent_memory"
branch_labels = None
depends_on = None

_AGENT = "agent_did VARCHAR NOT NULL REFERENCES agents(did) ON DELETE CASCADE"

TABLES = (
    f"""CREATE TABLE IF NOT EXISTS agent_sessions ({_AGENT}, role VARCHAR(40) NOT NULL, owner_id INTEGER NOT NULL, form JSONB NOT NULL,
        received_at TIMESTAMPTZ NOT NULL, since TIMESTAMPTZ NOT NULL, since_sent TIMESTAMPTZ NOT NULL, opened TIMESTAMPTZ,
        opened_sent TIMESTAMPTZ, used JSONB, weighed JSONB, last_call BIGINT, minute TIMESTAMPTZ NOT NULL, forms INTEGER NOT NULL,
        pushed_at TIMESTAMPTZ, PRIMARY KEY (agent_did, role))""",
    f"""CREATE TABLE IF NOT EXISTS agent_session_hours ({_AGENT}, role VARCHAR(40) NOT NULL, hour TIMESTAMPTZ NOT NULL,
        used JSONB NOT NULL, weighed JSONB, PRIMARY KEY (agent_did, role, hour))""",
    f"""CREATE TABLE IF NOT EXISTS agent_session_events (id BIGSERIAL PRIMARY KEY, {_AGENT}, role VARCHAR(40) NOT NULL,
        kind VARCHAR(8) NOT NULL, at TIMESTAMPTZ NOT NULL, sent TIMESTAMPTZ, n BIGINT, data JSONB NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_agent_session_events_role ON agent_session_events (agent_did, role, kind, at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_session_call ON agent_session_events (agent_did, role, n, sent) WHERE kind = 'call'",
    "CREATE INDEX IF NOT EXISTS ix_agent_sessions_owner ON agent_sessions (owner_id, received_at)",
)
NAMES = ("agent_session_events", "agent_session_hours", "agent_sessions")


def upgrade() -> None:
    for statement in TABLES:
        op.execute(statement)


def downgrade() -> None:
    for name in NAMES:
        op.execute(f"DROP TABLE IF EXISTS {name}")
