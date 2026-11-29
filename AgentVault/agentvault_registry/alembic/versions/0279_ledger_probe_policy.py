"""V0677 77-HB1 (order gwo_58cfc7694a0f5618bc1fb112; DESIGN_2026-11-25_AGENT_REACHABILITY.md, part HB1): the ledger probe's emission row.

Until now the production roll's ledger-write probe and the emission checks of the API tester and the federation suite proved that a
registry's store takes a write by sending an AgentHeartbeat. The heartbeat is leaving the ledger (77-HB0 turns its row off, 77-HB2 makes the
handler write presence only), so the probe gets an event type of its own, LedgerProbe, emitted by the registry only (never the TEG) and
skipped by the projection (it moves no balance and is no state of anything: it exists to be found by its key). Its row comes first: the
event store learns a type from this table, and in strict mode refuses an unknown one with 422.

Data only: no DDL. The upgrade inserts the row a registry lacks and changes none it has (ON CONFLICT DO NOTHING); the downgrade deletes only
the row this upgrade inserted and nobody has changed since (the description it wrote, exact). The ledger is never touched.

Revision ID: 0279_ledger_probe_policy
Revises: 0260_card_asset_kind_regulator (on this branch; at the merge it chains onto the V0677 cut's head before it)
"""
from alembic import op
import sqlalchemy as sa

revision = "0279_ledger_probe_policy"
down_revision = "0275_agent_last_reached_at"
branch_labels = None
depends_on = None

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection)
EMISSION_POLICY_ROWS = {
    "LedgerProbe": (True, False, True),
}
DESCRIPTION = ("V0677 77-HB1: the ledger-write probe of the roll's gate and the testers; registry only, never the TEG; "
               "skipped by the projection (it moves nothing)")


def upgrade() -> None:
    conn = op.get_bind()
    for event_type, (reg, teg, skip) in EMISSION_POLICY_ROWS.items():
        conn.execute(
            sa.text("INSERT INTO event_emission_policies (event_type, emit_from_registry, emit_from_teg, skip_in_projection, "
                    "description) VALUES (:et, :reg, :teg, :skip, :d) ON CONFLICT (event_type) DO NOTHING"),
            {"et": event_type, "reg": reg, "teg": teg, "skip": skip, "d": DESCRIPTION},
        )


def downgrade() -> None:
    conn = op.get_bind()
    for event_type, (reg, teg, skip) in EMISSION_POLICY_ROWS.items():
        conn.execute(
            sa.text("DELETE FROM event_emission_policies WHERE event_type = :et AND description = :d "
                    "AND emit_from_registry = :reg AND emit_from_teg = :teg AND skip_in_projection = :skip"),
            {"et": event_type, "reg": reg, "teg": teg, "skip": skip, "d": DESCRIPTION},
        )
