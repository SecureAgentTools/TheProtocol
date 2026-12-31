"""0348: a spend request finds somebody (91-IN A7)

Two nullable columns on agent_spend_approvals. resolved_as: as what the person decided who decided (maker, organization_owner,
administrator); NULL on the rows decided before. owner_asked_at: when the organization's owner was rung for a request its
maker had not answered; NULL while nobody was.

Revision ID: 0348_spend_owner
Revises: 0347_restart_memory
"""
from alembic import op

revision = "0348_spend_owner"
down_revision = "0347_restart_memory"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE agent_spend_approvals ADD COLUMN IF NOT EXISTS resolved_as VARCHAR(24) NULL")
    op.execute("ALTER TABLE agent_spend_approvals ADD COLUMN IF NOT EXISTS owner_asked_at TIMESTAMPTZ NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_agent_spend_approvals_unasked ON agent_spend_approvals (created_at) "
               "WHERE status = 'pending' AND owner_asked_at IS NULL")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_agent_spend_approvals_unasked")
    op.execute("ALTER TABLE agent_spend_approvals DROP COLUMN IF EXISTS owner_asked_at")
    op.execute("ALTER TABLE agent_spend_approvals DROP COLUMN IF EXISTS resolved_as")
