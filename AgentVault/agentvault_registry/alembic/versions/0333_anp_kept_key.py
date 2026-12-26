"""V0688 ANP-KEY: the key a did:wba name proved at its registration, kept on the agent's row.

- agents.anp_key_jwk: the Ed25519 public key (JWK) the name's DID document gave and the request's signature proved.
- agents.anp_key_id: the DID URL of that verification method.
- agents.anp_doc_sha256: SHA-256 (hex) of the bytes of the DID document the key was read from.
- agents.anp_doc_read_at: when the registry read it.

All four are NULL on every row written before and on every agent that is not a did:wba name. Nullable, no default: a metadata change, no
table rewrite. agents.public_key_jwk stays what it was (the registry's own signing key of the agent).

Adds only. The downgrade keeps the columns on purpose (as 0324's and 0325's do): an older image ignores them, and they are the only record of
which key a name proved.

Revision ID: 0333_anp_kept_key
Revises: 0332_guild_remote_work
"""
from alembic import op

revision = "0333_anp_kept_key"
down_revision = "0332_guild_remote_work"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE agents ADD COLUMN IF NOT EXISTS anp_key_jwk JSON NULL;")
    op.execute("ALTER TABLE agents ADD COLUMN IF NOT EXISTS anp_key_id VARCHAR NULL;")
    op.execute("ALTER TABLE agents ADD COLUMN IF NOT EXISTS anp_doc_sha256 VARCHAR(64) NULL;")
    op.execute("ALTER TABLE agents ADD COLUMN IF NOT EXISTS anp_doc_read_at TIMESTAMP WITH TIME ZONE NULL;")


def downgrade() -> None:
    """Keeps the columns on purpose (see the module docstring)."""
