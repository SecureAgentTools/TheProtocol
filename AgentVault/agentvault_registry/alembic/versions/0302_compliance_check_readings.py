"""V0679 79-CD0 (order gwo_5acd5c0efaf669d52f82994c; DESIGN_2026-11-28_COMPLIANCE_POLL.md section 1): the compliance poll's shared frame.

- registry_operating_state gains compliance_check_modes (each check's mode after policy_hash: off | dry_run | enforcing; absent = off) and
  compliance_check_last_cycles (what each check's last cycle did), both JSONB, default {}.
- compliance_check_readings: the latest reading of each check about each subject (state ok | drift | soon | unreadable | not_applicable;
  could_not_read set exactly when the state is unreadable), with the state before it.

- event_emission_policies rows for the checks' four state changes (ComplianceCheckDrift, ComplianceCheckSoon, ComplianceCheckUnreadable,
  ComplianceCheckCleared): registry only, never the TEG, skipped by the projection (they move nothing), as ComplianceDryRunDrift's.

Nothing is written into existing rows; no check is registered by this revision, so nothing reads or acts.

Revision ID: 0302_compliance_check_readings
Revises: 0301_fx_held_close
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0302_compliance_check_readings"
down_revision = "0301_fx_held_close"
branch_labels = None
depends_on = None

TABLE = "compliance_check_readings"
EMISSION_POLICY_ROWS = {
    "ComplianceCheckDrift": (True, False, True),
    "ComplianceCheckSoon": (True, False, True),
    "ComplianceCheckUnreadable": (True, False, True),
    "ComplianceCheckCleared": (True, False, True),
}
DESCRIPTION = ("V0679 79-CD0: a compliance check's change of state (services/compliance_checks); registry only, never the TEG; "
               "skipped by the projection (it moves nothing)")


def upgrade() -> None:
    for name, comment in (("compliance_check_modes", "79-CD0: per-check mode (off | dry_run | enforcing); absent = off"),
                          ("compliance_check_last_cycles", "79-CD0: each check's last cycle")):
        op.add_column("registry_operating_state", sa.Column(name, postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"),
                                                            nullable=False, comment=comment))
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("check_name", sa.String(48), nullable=False),
        sa.Column("subject_kind", sa.String(32), nullable=False),
        sa.Column("subject_id", sa.String(255), nullable=False),
        sa.Column("subject_name", sa.String(255), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("saw", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("could_not_read", sa.String(500), nullable=True),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("previous_state", sa.String(16), nullable=True),
        sa.Column("previous_saw", postgresql.JSONB(), nullable=True),
        sa.Column("previous_could_not_read", sa.String(500), nullable=True),
        sa.Column("previous_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("check_name", "subject_kind", "subject_id", name="uq_compliance_check_readings_subject"),
        sa.CheckConstraint("state IN ('ok', 'drift', 'soon', 'unreadable', 'not_applicable')", name="ck_compliance_check_readings_state"),
        sa.CheckConstraint("(state = 'unreadable') = (could_not_read IS NOT NULL)", name="ck_compliance_check_readings_unreadable"),
    )
    op.create_index("ix_compliance_check_readings_check_state", TABLE, ["check_name", "state"])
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
    op.drop_index("ix_compliance_check_readings_check_state", table_name=TABLE)
    op.drop_table(TABLE)
    for name in ("compliance_check_last_cycles", "compliance_check_modes"):
        op.drop_column("registry_operating_state", name)
