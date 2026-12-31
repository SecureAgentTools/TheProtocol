"""V0691 90-SM C1: the policy row of FxRouteDeadLettered (a route whose converted sum is held at the gateway).

The row is this registry's own row of FxRouteRefunded, the name those routes were written under until now, so that
who emits it stays as each network has it set. One row, nothing else; a registry without the older row gets none.

Revision ID: 0365_fx_route_held
Revises: 0359_registry_awake
"""
from alembic import op
from sqlalchemy import text

revision = "0365_fx_route_held"
down_revision = "0359_registry_awake"
branch_labels = None
depends_on = None

# (registry, TEG, skip in projection), as 0196 declares the row this one is copied from
EMISSION_POLICY_ROWS = {"FxRouteDeadLettered": (True, False, False)}

COPY = ("INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection) "
        "SELECT 'FxRouteDeadLettered', emit_from_teg, emit_from_registry, skip_in_projection "
        "FROM event_emission_policies WHERE event_type = 'FxRouteRefunded' ON CONFLICT (event_type) DO NOTHING")


def upgrade() -> None:
    op.get_bind().execute(text(COPY))


def downgrade() -> None:
    pass
