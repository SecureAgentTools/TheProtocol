"""V0677 77-HB3: the reachability change event's emission row, written first, and the two tables the reading keeps.

Revision ID: 0286_agent_reachability
Revises: 0285_declared_links
Create Date: 2026-11-25

DESIGN_2026-11-25_AGENT_REACHABILITY.md, core line 5: the ledger gets the change, not the pulse. One event,
AgentReachabilityChanged, when an agent's reading changes between reachable and not reachable and stays changed, at most
one per agent per hour (services/agent_reachability.py). Its policy row is written FIRST, before anything can emit the
type: registry yes, TEG never, skipped in projections (it moves no balance), as 0239's audit events.

Then the reading's two tables, both keyed to agents.did (a reading belongs to an agent this registry holds, never to
another registry's agent; an agent's hard delete takes its rows):
  agent_reachability          the stated reading, one row per agent (what the card states, 77-HB5), and the ledger's
                              last word for it with when the ledger heard it (the hourly limit)
  agent_reachability_changes  the durable list of the reading's changes (from, to, since), each announced one with its
                              event key, the ledger's previous word and when the emitter took it, how often it was
                              sent, the claim of the pass sending it, and when it was given up (refused for a day)

Nothing here touches the ledger: no event is written, rewritten or backfilled (the AgentHeartbeat rows stay where they
are), and the tables start empty (the first reading is the worker's, and it announces nothing). Idempotent (ON CONFLICT
DO NOTHING, IF NOT EXISTS); the downgrade drops the two tables and removes only this row.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0286_agent_reachability"
down_revision: Union[str, None] = "0285_declared_links"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection); a literal, because tests/test_emission_policy_catalog.py reads it from the AST
EMISSION_POLICY_ROWS = {
    "AgentReachabilityChanged": (True, False, True),
}
_NEW_TYPES = tuple(EMISSION_POLICY_ROWS)

_STATES = "('reachable', 'quiet', 'not_reachable', 'unknown')"


def upgrade() -> None:
    bind = op.get_bind()
    # 1. the emission row, before anything emits the type, its flags EMISSION_POLICY_ROWS' (the literal the catalog test
    #    reads), never a second copy in the SQL
    for evt, (reg, teg, skip) in EMISSION_POLICY_ROWS.items():
        bind.execute(text("""
            INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection)
            VALUES (:evt, :teg, :reg, :skip)
            ON CONFLICT (event_type) DO NOTHING
        """), {"evt": evt, "reg": reg, "teg": teg, "skip": skip})
    # 2. the stated reading, one row per agent this registry holds
    bind.execute(text(f"""
        CREATE TABLE IF NOT EXISTS agent_reachability (
            agent_did VARCHAR NOT NULL PRIMARY KEY REFERENCES agents (did) ON DELETE CASCADE,
            state VARCHAR(16) NOT NULL,
            since TIMESTAMP WITH TIME ZONE,
            changed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            ledger_state VARCHAR(16),
            ledger_at TIMESTAMP WITH TIME ZONE,
            CONSTRAINT ck_agent_reachability_state CHECK (state IN {_STATES}),
            CONSTRAINT ck_agent_reachability_ledger CHECK (ledger_state IS NULL OR ledger_state IN ('reachable', 'not_reachable'))
        )
    """))
    # 3. the durable list of its changes
    bind.execute(text(f"""
        CREATE TABLE IF NOT EXISTS agent_reachability_changes (
            id BIGSERIAL PRIMARY KEY,
            agent_did VARCHAR NOT NULL REFERENCES agents (did) ON DELETE CASCADE,
            from_state VARCHAR(16),
            to_state VARCHAR(16) NOT NULL,
            since TIMESTAMP WITH TIME ZONE,
            recorded_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            event_key VARCHAR(255),
            event_from VARCHAR(16),
            announced_at TIMESTAMP WITH TIME ZONE,
            emitted_at TIMESTAMP WITH TIME ZONE,
            emit_attempts INTEGER NOT NULL DEFAULT 0,
            emit_claimed_until TIMESTAMP WITH TIME ZONE,
            emit_gave_up_at TIMESTAMP WITH TIME ZONE,
            CONSTRAINT uq_agent_reachability_changes_event_key UNIQUE (event_key),
            CONSTRAINT ck_agent_reachability_changes_to CHECK (to_state IN {_STATES}),
            CONSTRAINT ck_agent_reachability_changes_from CHECK (from_state IS NULL OR from_state IN {_STATES})
        )
    """))
    bind.execute(text("CREATE INDEX IF NOT EXISTS ix_agent_reachability_changes_did "
                      "ON agent_reachability_changes (agent_did, id)"))
    bind.execute(text("CREATE INDEX IF NOT EXISTS ix_agent_reachability_changes_unemitted "
                      "ON agent_reachability_changes (id) WHERE event_key IS NOT NULL AND emitted_at IS NULL "
                      "AND emit_gave_up_at IS NULL"))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(text("DROP TABLE IF EXISTS agent_reachability_changes"))
    bind.execute(text("DROP TABLE IF EXISTS agent_reachability"))
    bind.execute(text("DELETE FROM event_emission_policies WHERE event_type IN ("
                      + ",".join(f"'{t}'" for t in _NEW_TYPES) + ")"))
