"""V0669, the Batch B cut: emission-policy rows for the three organization events only the agent door writes.

Revision ID: 0241_org_door_audit_events
Revises: 0240_chat_room_names_owner
Create Date: 2026-11-20

C1's door (routers/org_commission.py, an organization's agent commissioning Guild work) writes the organization event at each of its seven
write routes through T6's services/org_audit.audited. Four are the developer door's types (0239); three are its own: the room an order shows
in, a payout to another registry taken to a dispute, and a held payout ended. (The room's event, OrganizationWorkOrderRoomNamed, is written by the
developer door too, since T9: POST /organizations/{org}/work-orders/{oid}/room.) One row each, as 0239's: registry yes, TEG no, audit only
(skip_in_projection: no balance impact). Idempotent (ON CONFLICT DO NOTHING); the downgrade removes only these rows.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0241_org_door_audit_events"
down_revision: Union[str, None] = "0240_chat_room_names_owner"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection); a literal, because tests/test_emission_policy_catalog.py reads it from the AST
EMISSION_POLICY_ROWS = {
    "OrganizationWorkOrderRoomNamed": (True, False, True),
    "OrganizationWorkOrderPayoutDisputed": (True, False, True),
    "OrganizationWorkOrderHeldPayoutEnded": (True, False, True),
}
_NEW_TYPES = tuple(EMISSION_POLICY_ROWS)


def upgrade() -> None:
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
