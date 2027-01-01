"""V0692 92-FX: who paid a payment that arrived through the currency exchange (services/fx_arrivals).

The ledger keeps such a credit with the exchange's own account as its sender and the key of the leg as its note, so the
paying side is written down here when this registry learns it: from the paying network's copied FxSwapSettled event, or,
for a route delivered here, from the request that asked for the delivery. Nothing here moves or counts units.

Revision ID: 0371_fx_arrivals
Revises: 0370_memory_role_proposals
"""
from alembic import op

revision = "0371_fx_arrivals"
down_revision = "0370_memory_role_proposals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS fx_arrivals (
        swap_id        VARCHAR(80) PRIMARY KEY,
        ledger_ref     VARCHAR(80) NOT NULL UNIQUE,
        receiver_did   VARCHAR(255) NOT NULL,
        payer_did      VARCHAR(255),
        amount         NUMERIC(36, 18) NOT NULL,
        sent_amount    NUMERIC(36, 18),
        sent_currency  VARCHAR(16),
        rate           NUMERIC(36, 18),
        source_teg     VARCHAR(255),
        note           TEXT,
        filed_at       TIMESTAMPTZ NOT NULL DEFAULT now())""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS fx_arrivals")
