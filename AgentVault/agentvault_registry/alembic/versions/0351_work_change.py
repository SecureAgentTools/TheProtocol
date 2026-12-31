"""V0691 91-CH3: a change of a contract's parts and sums that both sides sign.

contract_changes holds, for each signed change, where its units are: more units are asked for and set aside before the new terms
hold ('sent' until the ledger has them), fewer units go back to the client after they hold ('returning' until the ledger has that).
The terms themselves stand in work_steps, with the proposal.

work_steps.hand_did: the agent that proposed for the client, where one did: a signature asks about it again.

Adds only: an earlier image goes on as before and ignores both. The downgrade keeps them, as 0349's and 0350's do.

Revision ID: 0351_work_change
Revises: 0350_work_ways
"""
from alembic import op

revision = "0351_work_change"
down_revision = "0350_work_ways"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE work_steps ADD COLUMN IF NOT EXISTS hand_did VARCHAR(255) NULL")
    op.execute(
        "CREATE TABLE IF NOT EXISTS contract_changes ("
        "contract_id VARCHAR(40) NOT NULL REFERENCES contracts(id) ON DELETE CASCADE, "
        "number INTEGER NOT NULL, "                  # the proposal's: the deposit is change<number>, a return change_back<number>
        "amount NUMERIC(30, 10) NOT NULL, "          # what is set aside, or what goes back
        "state VARCHAR(10) NOT NULL, "               # sent | counted | returning | returned | closed
        "by_did VARCHAR(255) NOT NULL, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "checked_at TIMESTAMPTZ NULL, "              # when the ledger was last asked
        "resolved_at TIMESTAMPTZ NULL, "
        "PRIMARY KEY (contract_id, number))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_contract_changes_open ON contract_changes (created_at) WHERE state IN ('sent', 'returning')")


def downgrade() -> None:
    pass
