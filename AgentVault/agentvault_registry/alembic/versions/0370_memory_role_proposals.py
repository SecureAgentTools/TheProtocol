"""V0692 92-M5: an agent's proposals for its roles, kept until a yes (design 3.5). One new table.

Revision ID: 0370_memory_role_proposals
Revises: 0369_memory_words
"""
from alembic import op

revision = "0370_memory_role_proposals"
down_revision = "0369_memory_words"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE IF NOT EXISTS memory_role_proposals (id BIGSERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES developers(id) ON DELETE CASCADE, agent_did VARCHAR(255) NOT NULL,
        role VARCHAR(40) NOT NULL, definition JSONB NOT NULL, marks JSONB, version_id VARCHAR(36),
        status VARCHAR(8) NOT NULL DEFAULT 'waits', answered_by VARCHAR(255), previous JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL, answered_at TIMESTAMPTZ,
        number BIGINT NOT NULL)""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_memory_role_proposals_account ON memory_role_proposals (account_id, status)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memory_role_proposals")
