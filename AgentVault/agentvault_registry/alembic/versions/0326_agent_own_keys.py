"""V0688 87-HK: the keys agents made themselves, for which this registry issued certificates (services/agent_own_key).

- agent_own_keys: one row per agent and key: its algorithm, its id (the first 16 hex characters of the SHA-256 of the raw public key), its public
  half, when the first and the latest certificate for it were issued and until when the latest one holds, and when and by whom it was ended. At
  most one per agent is in force, the key of its latest certificate.

Adds one table; nothing writes it until an agent enrolls with a certificate request. The downgrade drops it: an agent's next enrollment writes its
key again.

Revision ID: 0326_agent_own_keys
Revises: 0325_guild_cross_root
"""
from alembic import op

revision = "0326_agent_own_keys"
down_revision = "0325_guild_cross_root"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS agent_own_keys (
            id BIGSERIAL PRIMARY KEY,
            agent_did VARCHAR(255) NOT NULL,
            alg VARCHAR(8) NOT NULL,
            key_id VARCHAR(16) NOT NULL,
            public_key VARCHAR(64) NOT NULL,
            first_certificate_at TIMESTAMPTZ NOT NULL,
            last_certificate_at TIMESTAMPTZ NOT NULL,
            certificate_until TIMESTAMPTZ NOT NULL,
            ended_at TIMESTAMPTZ NULL,
            ended_by VARCHAR(64) NULL,
            CONSTRAINT uq_agent_own_keys_key UNIQUE (agent_did, key_id)
        );
    """)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_agent_own_keys_in_force ON agent_own_keys (agent_did) WHERE ended_at IS NULL;")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_own_keys;")
