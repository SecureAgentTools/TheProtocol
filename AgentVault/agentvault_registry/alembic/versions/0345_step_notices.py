"""V0689 89-ES: the notices of the steps.

guild_step_outbox: a notice to the registry of an agent elsewhere, written with the event and sent until it is answered
(services/step_outbox). guild_remote_work.state: where the work this registry's agent bid on stands, as its host said, and
state_seq the number of the host's event that said so: a notice that is not newer changes nothing.
contract_replicas.own_act: the status that the provider's own relayed act leads to, so its line is not for its maker.
agent_spend_approvals.notice_at: when the agent heard what became of its request; the requests that had run out before are marked
here, so nobody hears of them late.

Adds only. The downgrade keeps the table and the columns on purpose (as 0338's does): an older image ignores them.

Revision ID: 0345_step_notices
Revises: 0338_contract_card
"""
from alembic import op

revision = "0345_step_notices"
down_revision = "0338_contract_card"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS guild_step_outbox ("
        "id BIGSERIAL PRIMARY KEY, "
        "order_id VARCHAR(40) NOT NULL, "
        "seq INTEGER NOT NULL, "                     # the order's event the notice is about
        "worker_did VARCHAR(255) NOT NULL, "
        "home VARCHAR(500) NOT NULL, "               # that agent's own registry, as its bid named it
        "kind VARCHAR(32) NOT NULL, "
        "tries INTEGER NOT NULL DEFAULT 0, "
        "tried_at TIMESTAMPTZ NULL, "
        "answer INTEGER NULL, "                      # the status the home last answered
        "done_at TIMESTAMPTZ NULL, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_guild_step_outbox_step UNIQUE (order_id, seq, worker_did))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_guild_step_outbox_open ON guild_step_outbox (created_at) WHERE done_at IS NULL")
    op.execute("ALTER TABLE IF EXISTS guild_remote_work ADD COLUMN IF NOT EXISTS state VARCHAR(20) NULL")
    op.execute("ALTER TABLE IF EXISTS guild_remote_work ADD COLUMN IF NOT EXISTS state_seq INTEGER NULL")
    op.execute("ALTER TABLE IF EXISTS contract_replicas ADD COLUMN IF NOT EXISTS own_act VARCHAR(16) NULL")  # the provider's act on its way
    op.execute("ALTER TABLE agent_spend_approvals ADD COLUMN IF NOT EXISTS notice_at TIMESTAMPTZ NULL")
    op.execute("UPDATE agent_spend_approvals SET notice_at = now() WHERE notice_at IS NULL AND (status = 'expired' OR expires_at < now())")
    op.execute("CREATE INDEX IF NOT EXISTS ix_agent_spend_approvals_unheard ON agent_spend_approvals (expires_at) "
               "WHERE notice_at IS NULL AND status IN ('pending', 'approved', 'expired')")


def downgrade() -> None:
    """Keeps the table and the columns on purpose (see the module docstring)."""
