"""V0691 91-CH2: the ways out of a dispute without a ruling.

The emission-policy rows for the organization audit events of "let it go" and of a proposal (made, signed, declined or taken
back) on an organization's order, at the developer's door and at the agent door: registry yes, TEG no, audit only. Pay after all is an accept and keeps the accept's event. A proposal (a split
both sign) keeps the side that made it, and the mandate and the permit it was made under: revoked, it says nothing any more.

Adds only: an earlier image goes on as before. The downgrade keeps everything, as 0349's does.

Revision ID: 0350_work_ways
Revises: 0364_agent_org_times
"""
from alembic import op
from sqlalchemy import text

revision = "0350_work_ways"
down_revision = "0364_agent_org_times"
branch_labels = None
depends_on = None

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection); a literal, because tests/test_emission_policy_catalog.py reads it from the AST
EMISSION_POLICY_ROWS = {
    "OrganizationWorkOrderLetGo": (True, False, True),
    "OrganizationWorkOrderProposed": (True, False, True),
    "OrganizationWorkOrderProposalSigned": (True, False, True),
    "OrganizationWorkOrderProposalEnded": (True, False, True),
}


def upgrade() -> None:
    op.execute("ALTER TABLE work_steps ADD COLUMN IF NOT EXISTS side VARCHAR(8)")
    op.execute("ALTER TABLE work_steps ADD COLUMN IF NOT EXISTS mandate_id VARCHAR(44)")
    op.execute("ALTER TABLE work_steps ADD COLUMN IF NOT EXISTS permit_id BIGINT")
    bind = op.get_bind()
    for event_type in EMISSION_POLICY_ROWS:
        bind.execute(text("INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection) "
                          "VALUES (:e, false, true, true) ON CONFLICT (event_type) DO NOTHING"), {"e": event_type})


def downgrade() -> None:
    pass
