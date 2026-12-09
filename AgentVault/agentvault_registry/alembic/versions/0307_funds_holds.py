"""V0682 82-FH: the funds hold's record on the registry (services/funds_hold).

The hold itself lives on the TEG (its table teg_funds_holds, checked by its routes and its database check). The registry
keeps the act behind each hold: whose account it covers, who placed it and why, the presence that approved it, the
statement of reasons the owner was sent, and every later act on it.

- agent_funds_holds: one row per hold. agent_did is the agent the act named; purse_did is the account the TEG holds (the
  agent's own, or for an agent without a wallet the purse it spends, services/spawn_anchor). amount empty means the
  whole account. teg_hold_id is the TEG's public id of the hold, mode the mode the TEG stored (the lower of the
  registry's and its own). expires_at is when the hold ends unless a person renews it; the expiry worker ends it.
  A release is recorded here first and sent to the TEG last (teg_released_at once the TEG confirmed it): until then the
  money stays held, and the worker sends it again.
- agent_funds_hold_acts: one row per act (place, renew, release, escalate, expire), with the actor, the presence method
  the act was approved with, and the act id the TEG keeps (a repeated act is answered from it).
- event_emission_policies rows for AgentFundsHeld, AgentFundsReleased and AgentFundsEscalated: registry only, never the
  TEG, skipped by the projection (a hold moves nothing), as AgentSuspended's.

Nothing existing is changed; with FUNDS_HOLD_MODE off (the default) nothing writes these tables.

Revision ID: 0307_funds_holds
Revises: 0306_forensic_findings
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0307_funds_holds"
down_revision = "0306_forensic_findings"
branch_labels = None
depends_on = None

HOLDS = "agent_funds_holds"
ACTS = "agent_funds_hold_acts"

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection)
EMISSION_POLICY_ROWS = {
    "AgentFundsHeld": (True, False, True),
    "AgentFundsReleased": (True, False, True),
    "AgentFundsEscalated": (True, False, True),
}
DESCRIPTION = ("V0682 82-FH: a funds hold's act (services/funds_hold); registry only, never the TEG; skipped by the "
               "projection (a hold moves nothing)")


def upgrade() -> None:
    op.create_table(
        HOLDS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("teg_hold_id", sa.String(64), nullable=False, unique=True),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("purse_did", sa.String(255), nullable=False),
        sa.Column("amount", sa.Numeric(36, 18), nullable=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("claim_ref", sa.String(255), nullable=True),
        sa.Column("also_suspended", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("placed_by", sa.Integer(), nullable=False),
        sa.Column("place_presence", sa.String(16), nullable=False),
        sa.Column("place_act_id", sa.String(64), nullable=False, unique=True),
        sa.Column("placed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("renewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_reason", sa.String(16), nullable=True),
        sa.Column("teg_released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("owner_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_alert_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("buy_orders_cancelled", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.CheckConstraint("source IN ('admin', 'claim', 'alarm', 'regulator')", name="ck_agent_funds_holds_source"),
        sa.CheckConstraint("mode IN ('shadow', 'enforce')", name="ck_agent_funds_holds_mode"),
        sa.CheckConstraint("amount IS NULL OR amount > 0", name="ck_agent_funds_holds_amount"),
        sa.CheckConstraint("release_reason IS NULL OR release_reason IN ('released', 'expired', 'resolved')",
                           name="ck_agent_funds_holds_release_reason"),
        sa.CheckConstraint("(released_at IS NULL) = (release_reason IS NULL)", name="ck_agent_funds_holds_released"),
    )
    op.create_index("ix_agent_funds_holds_purse_active", HOLDS, ["purse_did"],
                    postgresql_where=sa.text("released_at IS NULL"))
    op.create_index("ix_agent_funds_holds_agent", HOLDS, ["agent_did"])
    op.create_index("ix_agent_funds_holds_expires_active", HOLDS, ["expires_at"],
                    postgresql_where=sa.text("released_at IS NULL"))
    op.create_table(
        ACTS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("hold_id", sa.Integer(), sa.ForeignKey(f"{HOLDS}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("act", sa.String(16), nullable=False),
        sa.Column("act_id", sa.String(64), nullable=False, unique=True),
        sa.Column("actor", sa.Integer(), nullable=True),
        sa.Column("presence", sa.String(16), nullable=False),
        sa.Column("detail", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("act IN ('place', 'renew', 'release', 'escalate', 'expire')", name="ck_agent_funds_hold_acts_act"),
    )
    op.create_index("ix_agent_funds_hold_acts_hold", ACTS, ["hold_id"])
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
    op.drop_index("ix_agent_funds_hold_acts_hold", table_name=ACTS)
    op.drop_table(ACTS)
    op.drop_index("ix_agent_funds_holds_expires_active", table_name=HOLDS)
    op.drop_index("ix_agent_funds_holds_agent", table_name=HOLDS)
    op.drop_index("ix_agent_funds_holds_purse_active", table_name=HOLDS)
    op.drop_table(HOLDS)
