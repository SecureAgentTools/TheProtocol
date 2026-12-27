"""V0689 89-OC: where a contract's card stands, as an order's (0249's two columns): the chat and the card.

Adds columns only. The downgrade keeps them on purpose (as 0324's and 0335's do): an older image ignores them.

Revision ID: 0338_contract_card
Revises: 0337_spend_admission
"""
from alembic import op

revision = "0338_contract_card"
down_revision = "0337_spend_admission"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS announce_conversation_id VARCHAR(36) NULL "
               "CONSTRAINT fk_contracts_announce_conversation_id REFERENCES conversations(id) ON DELETE SET NULL;")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS announce_message_id VARCHAR(36) NULL;")


def downgrade() -> None:
    """Keeps the columns on purpose (see the module docstring)."""
