"""V0691 91-CH: rounds of changes on a delivery.

work_steps holds each round a payer asked for (and, later, each proposal two sides sign): the work it is on, its number, who
asked, the words, the date and how it was answered. On an order's row and on a contract part's row: round_no (rounds asked so
far) and again_by ('test' or 'payer': who left the worker the time that again_until names).

Also one emission-policy row each for the two organization audit events of a round (an organization's order, at the developer's
door and at the agent door): registry yes, TEG no, audit only.

Adds only: round_no defaults to 0 and again_by stays empty, so an earlier image goes on writing these rows as before. The
downgrade keeps everything (as 0344's does): an earlier image ignores it.

Revision ID: 0349_work_steps
Revises: 0348_spend_owner
"""
from alembic import op
from sqlalchemy import text

revision = "0349_work_steps"
down_revision = "0348_spend_owner"
branch_labels = None
depends_on = None

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection); a literal, because tests/test_emission_policy_catalog.py reads it from the AST
EMISSION_POLICY_ROWS = {
    "OrganizationWorkOrderChangesAsked": (True, False, True),
    "OrganizationWorkOrderMoreTime": (True, False, True),
}


def upgrade() -> None:
    op.execute("CREATE TABLE IF NOT EXISTS work_steps ("
               "id BIGSERIAL PRIMARY KEY, rail VARCHAR(24) NOT NULL, work VARCHAR(80) NOT NULL, part INTEGER NOT NULL DEFAULT 0, "
               "kind VARCHAR(16) NOT NULL, number INTEGER NOT NULL, by_did VARCHAR(255) NOT NULL, words TEXT, terms JSONB, "
               "digest VARCHAR(80), held NUMERIC(30,10), until TIMESTAMPTZ, answer VARCHAR(16), answered_by VARCHAR(255), "
               "answered_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
               "CONSTRAINT uq_work_steps_number UNIQUE (rail, work, part, kind, number))")
    for table in ("guild_work_orders", "contract_milestones"):
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS round_no INTEGER NOT NULL DEFAULT 0")
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS again_by VARCHAR(8)")
    bind = op.get_bind()
    for event_type in EMISSION_POLICY_ROWS:
        bind.execute(text("INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection) "
                          "VALUES (:e, false, true, true) ON CONFLICT (event_type) DO NOTHING"), {"e": event_type})


def downgrade() -> None:
    pass
