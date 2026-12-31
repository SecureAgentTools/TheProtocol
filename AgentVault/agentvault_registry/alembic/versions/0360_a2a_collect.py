"""V0691 91-PC: a service collects what it was promised.

a2a_collect_permits: the payer's owner names a service for one of their agents, with an amount for a day. One open row for a
pair; a changed amount ends the old row and writes a new one.

a2a_payment_authorizations: what the collection needs on the token (the permission it was taken up under, what the service
says it delivered, when it is collected, since when the wallet was short, when a transfer was started and who paid, the refusal).

disputes.payment_token_id: the dispute about one payment, at most one.

Adds only. An earlier image reads none of it and leaves a token in the state `claimed` alone.

Revision ID: 0360_a2a_collect
Revises: 0365_fx_route_held
"""
from alembic import op

revision = "0360_a2a_collect"
down_revision = "0365_fx_route_held"
branch_labels = None
depends_on = None

_TOKEN_COLUMNS = (
    ("collect_permit_id", "BIGINT"), ("delivered_at", "TIMESTAMPTZ"), ("answer_digest", "VARCHAR(64)"),
    ("delivered_note", "VARCHAR(200)"), ("delivered_task_id", "VARCHAR(255)"), ("collect_at", "TIMESTAMPTZ"), ("asked_at", "TIMESTAMPTZ"), ("short_since", "TIMESTAMPTZ"),
    ("settling_at", "TIMESTAMPTZ"), ("settled_by", "VARCHAR(16)"), ("refused_at", "TIMESTAMPTZ"),
    ("refused_reason", "VARCHAR(40)"), ("refused_note", "VARCHAR(200)"),
)


def upgrade() -> None:
    op.execute("CREATE TABLE IF NOT EXISTS a2a_collect_permits (id BIGSERIAL PRIMARY KEY, payer_did VARCHAR(255) NOT NULL, "
               "service_did VARCHAR(255) NOT NULL, units_per_day NUMERIC(30, 6) NOT NULL CHECK (units_per_day > 0), "
               "given_by INTEGER, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), ended_at TIMESTAMPTZ, ended_by INTEGER)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_a2a_collect_permits_open ON a2a_collect_permits (payer_did, service_did) "
               "WHERE ended_at IS NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_a2a_collect_permits_payer ON a2a_collect_permits (payer_did)")
    for column, kind in _TOKEN_COLUMNS:
        op.execute(f"ALTER TABLE a2a_payment_authorizations ADD COLUMN IF NOT EXISTS {column} {kind}")
    op.execute("CREATE INDEX IF NOT EXISTS ix_a2a_payment_authorizations_claimed ON a2a_payment_authorizations (collect_at) "
               "WHERE status = 'claimed'")
    op.execute("CREATE INDEX IF NOT EXISTS ix_a2a_payment_authorizations_permit ON a2a_payment_authorizations (collect_permit_id) "
               "WHERE collect_permit_id IS NOT NULL")
    op.execute("ALTER TABLE disputes ADD COLUMN IF NOT EXISTS payment_token_id VARCHAR(36)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_disputes_payment_token ON disputes (payment_token_id) "
               "WHERE payment_token_id IS NOT NULL")


def downgrade() -> None:
    pass
