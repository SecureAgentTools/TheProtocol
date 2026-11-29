"""V0677 77-H1 (order gwo_7f5eafb342d48f00ea725f99; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H1): the acts done at an
organization's agent door under a permit, and the organization event of the permit's issue.

`org_door_permit_uses`: one row per act a hand does at the door under a permit (post, award, verify, cancel; a read is never recorded):
the permit, the organization, the commissioner of record (the permit's issuer), the holder, the right, the order and a post's bounty.
It counts a permit's acts and amount per day (services/org_door_permits.day_check) and puts a hand's post in its commissioner's own
day budget (services/org_treasury.commissioner_day_committed). No foreign key on `order_id`: a post's row is written just before its
order, in the same transaction. A new table, empty: nothing is backfilled (before this, no permit acted at the door).

One emission-policy row, as 0241's: OrganizationDoorPermitIssued, the organization event of the door's issue route (registry yes,
TEG no, audit only). Idempotent (ON CONFLICT DO NOTHING); the downgrade removes only this row and the table.

Revision ID: 0283_org_door_permit_uses
Revises: 0282_exchange_held_escrow_ix
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision: str = "0283_org_door_permit_uses"
down_revision: Union[str, None] = "0282_exchange_held_escrow_ix"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection); a literal, because tests/test_emission_policy_catalog.py reads it from the AST
EMISSION_POLICY_ROWS = {
    "OrganizationDoorPermitIssued": (True, False, True),
}
_NEW_TYPES = tuple(EMISSION_POLICY_ROWS)


def upgrade() -> None:
    op.create_table(
        "org_door_permit_uses",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("permit_id", sa.BigInteger(), sa.ForeignKey("agent_capability_tokens.id", ondelete="CASCADE"), nullable=False),
        sa.Column("org_id", sa.String(64), nullable=False),
        sa.Column("commissioner_did", sa.String(120), nullable=False),
        sa.Column("holder_did", sa.String(120), nullable=False),
        sa.Column("door_right", sa.String(16), nullable=False),
        sa.Column("order_id", sa.String(40), nullable=True),
        sa.Column("amount", sa.Numeric(30, 10), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_org_door_permit_uses_permit", "org_door_permit_uses", ["permit_id", "created_at"])
    op.create_index("ix_org_door_permit_uses_order", "org_door_permit_uses", ["order_id", "commissioner_did"])
    bind = op.get_bind()
    for evt in _NEW_TYPES:
        bind.execute(text("""
            INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection)
            VALUES (:evt, false, true, true)
            ON CONFLICT (event_type) DO NOTHING
        """), {"evt": evt})


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(text("DELETE FROM event_emission_policies WHERE event_type IN ("
                      + ",".join(f"'{t}'" for t in _NEW_TYPES) + ")"))
    op.drop_index("ix_org_door_permit_uses_order", table_name="org_door_permit_uses")
    op.drop_index("ix_org_door_permit_uses_permit", table_name="org_door_permit_uses")
    op.drop_table("org_door_permit_uses")
