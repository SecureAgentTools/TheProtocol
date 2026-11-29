"""V0669 T6 (gwo_27b42348): emission-policy rows for the organization audit events written at every door.

Revision ID: 0239_org_audit_events
Revises: 0238_distribution_releases
Create Date: 2026-11-20

The organization router's silent write routes now write an organization event each (services/org_audit.audited over the existing _emit_org_event): the organization's update
and settings (key names only, never values), teams and their members, an invitation revoked, the approver flag, the treasury's creation, work orders (post, award, verify,
cancel), agents assigned and unassigned, the logo, an agent's mark and agent requests. One policy row per new type, as the existing sixteen: registry yes, TEG no, audit
only (skip_in_projection: no balance impact). Idempotent (ON CONFLICT DO NOTHING); the downgrade removes only these rows.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0239_org_audit_events"
down_revision: Union[str, None] = "0238_distribution_releases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection); a literal, because tests/test_emission_policy_catalog.py reads it from the AST
EMISSION_POLICY_ROWS = {
    "OrganizationUpdated": (True, False, True),
    "OrganizationSettingsChanged": (True, False, True),
    "OrganizationTeamCreated": (True, False, True),
    "OrganizationTeamUpdated": (True, False, True),
    "OrganizationTeamDeleted": (True, False, True),
    "OrganizationInvitationRevoked": (True, False, True),
    "OrganizationTeamMemberAdded": (True, False, True),
    "OrganizationTeamMemberRemoved": (True, False, True),
    "OrganizationApproverChanged": (True, False, True),
    "OrganizationTreasuryCreated": (True, False, True),
    "OrganizationWorkOrderPosted": (True, False, True),
    "OrganizationWorkOrderAwarded": (True, False, True),
    "OrganizationWorkOrderVerified": (True, False, True),
    "OrganizationWorkOrderCancelled": (True, False, True),
    "OrganizationAgentAssigned": (True, False, True),
    "OrganizationAgentUnassigned": (True, False, True),
    "OrganizationLogoChanged": (True, False, True),
    "OrganizationLogoRemoved": (True, False, True),
    "OrganizationAgentMarkChanged": (True, False, True),
    "OrganizationAgentRequested": (True, False, True),
    "OrganizationAgentRequestAccepted": (True, False, True),
    "OrganizationAgentRequestDeclined": (True, False, True),
    "OrganizationAgentRequestWithdrawn": (True, False, True),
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
