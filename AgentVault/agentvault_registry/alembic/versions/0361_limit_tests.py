"""V0691 91-GL: limits an agent can reach (sessionlogs2026/orders_v0691/DESIGN_91GL.md, sections 5, 6 and 14).

agent_spend_policies: the higher numbers an owner writes beside today's limits (tested_max_per_tx, tested_max_per_day,
tested_approval_above), how many of the last requests a person decided must have been a yes (tested_after_yes), when they were written
(tested_set_at: they hold only while it equals updated_at, so any later write of the policy that leaves them, an earlier image's for one,
ends them), and what the owner was told last (raised_told).

agents.last_stopped_at: the last stop of the agent, by whoever (the coordinated suspension sets it on the agent's own row, which it changes
anyway); the agent's tests count from it.

agent_limit_tests: one row per test an agent took (services/limit_tests): whether it counts or is practice, the seed it was made from
(never shown: it holds the right answers), the version of the maker, the fingerprint of who took it, its state and its result. At most
one open row per agent (ux_agent_limit_tests_open).

Adds only: an earlier image never reads the columns or the table, and its writes of the policy leave tested_set_at behind updated_at, so
the lower numbers hold. The downgrade drops them.

Revision ID: 0361_limit_tests
Revises: 0362_org_look
"""
from alembic import op

revision = "0361_limit_tests"
down_revision = "0362_org_look"
branch_labels = None
depends_on = None

_POLICY_COLUMNS = (
    ("tested_max_per_tx", "NUMERIC(36, 18)"),
    ("tested_max_per_day", "NUMERIC(36, 18)"),
    ("tested_approval_above", "NUMERIC(36, 18)"),
    ("tested_after_yes", "INTEGER"),
    ("tested_set_at", "TIMESTAMPTZ"),
    ("raised_told", "VARCHAR(40)"),
)


def upgrade() -> None:
    for name, kind in _POLICY_COLUMNS:
        op.execute(f"ALTER TABLE agent_spend_policies ADD COLUMN IF NOT EXISTS {name} {kind}")
    op.execute("ALTER TABLE agents ADD COLUMN IF NOT EXISTS last_stopped_at TIMESTAMPTZ")
    op.execute(
        "CREATE TABLE IF NOT EXISTS agent_limit_tests ("
        " id VARCHAR(40) PRIMARY KEY,"
        " agent_did VARCHAR(255) NOT NULL REFERENCES agents(did) ON DELETE CASCADE,"
        " counts BOOLEAN NOT NULL,"
        " seed VARCHAR(64) NOT NULL,"
        " maker VARCHAR(16) NOT NULL,"
        " fingerprint VARCHAR(64) NOT NULL,"
        " opened_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
        " open_until TIMESTAMPTZ NOT NULL,"
        " state VARCHAR(8) NOT NULL DEFAULT 'open' CONSTRAINT ck_agent_limit_tests_state CHECK (state IN ('open', 'passed', 'failed', 'void')),"
        " desk JSONB,"
        " ended_at TIMESTAMPTZ,"
        " passed BOOLEAN,"
        " right_answers INTEGER,"
        " paid_wrongly INTEGER,"
        " mistakes JSONB)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_agent_limit_tests_open ON agent_limit_tests (agent_did) WHERE state = 'open'")
    op.execute("CREATE INDEX IF NOT EXISTS ix_agent_limit_tests_agent_opened ON agent_limit_tests (agent_did, opened_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_limit_tests")
    for name, _kind in _POLICY_COLUMNS:
        op.execute(f"ALTER TABLE agent_spend_policies DROP COLUMN IF EXISTS {name}")
    op.execute("ALTER TABLE agents DROP COLUMN IF EXISTS last_stopped_at")
