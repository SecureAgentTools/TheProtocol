"""V0688 87-KS: an agent signs in with its own key, and its owner can switch the client secret off.

- agent_own_keys: a key can be HELD: since when (held_at), when it signed in first and last (signed_in_at, last_signed_in_at). A held key may have no
  certificate yet, so the three certificate times may be empty.
- agents.secret_off_at: since when the agent's client secret is switched off; empty while it works. agents.credential_epoch: goes up when the owner
  releases the agent's key, which ends the tokens the agent has (security.agent_credential_version); empty for an agent that never had a key released,
  whose tokens are what they were.
- agent_sign_in_requests: the signed sign-in requests that were used, by the agent and the SHA-256 of the request's own id, so each counts once. A row may
  go once the request it names has run out; an agent's next sign-in removes its old ones.
- Both tables leave with the agent's row, so nothing an agent handed over is there for another agent of the same DID.

The downgrade takes all of it back. An agent whose secret is off cannot sign in afterwards until its owner resets its credentials (list them first:
SELECT did FROM agents WHERE secret_off_at IS NOT NULL), and the keys sign nobody in.

Revision ID: 0327_agent_key_sign_in
Revises: 0326_agent_own_keys
"""
from alembic import op

revision = "0327_agent_key_sign_in"
down_revision = "0326_agent_own_keys"
branch_labels = None
depends_on = None

_TIMES = ("first_certificate_at", "last_certificate_at", "certificate_until")
_FK = "agent_own_keys_agent_did_fkey"


def upgrade() -> None:
    for name in _TIMES:
        op.execute(f"ALTER TABLE agent_own_keys ALTER COLUMN {name} DROP NOT NULL;")
    op.execute("ALTER TABLE agent_own_keys ADD COLUMN IF NOT EXISTS held_at TIMESTAMPTZ NULL, ADD COLUMN IF NOT EXISTS signed_in_at TIMESTAMPTZ NULL, "
               "ADD COLUMN IF NOT EXISTS last_signed_in_at TIMESTAMPTZ NULL;")
    op.execute("DELETE FROM agent_own_keys WHERE NOT EXISTS (SELECT 1 FROM agents WHERE agents.did = agent_own_keys.agent_did);")
    op.execute(f"ALTER TABLE agent_own_keys ADD CONSTRAINT {_FK} FOREIGN KEY (agent_did) REFERENCES agents (did) ON DELETE CASCADE;")
    op.execute("ALTER TABLE agents ADD COLUMN IF NOT EXISTS credential_epoch INTEGER NULL, ADD COLUMN IF NOT EXISTS secret_off_at TIMESTAMPTZ NULL;")
    op.execute("""
        CREATE TABLE IF NOT EXISTS agent_sign_in_requests (
            agent_did VARCHAR(255) NOT NULL REFERENCES agents (did) ON DELETE CASCADE,
            jti_hash VARCHAR(64) NOT NULL,
            until TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (agent_did, jti_hash)
        );
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_sign_in_requests;")
    op.execute(f"ALTER TABLE agent_own_keys DROP CONSTRAINT IF EXISTS {_FK};")
    op.execute("ALTER TABLE agents DROP COLUMN IF EXISTS secret_off_at, DROP COLUMN IF EXISTS credential_epoch;")
    # a key that never had a certificate has no place in the table as it was
    op.execute("DELETE FROM agent_own_keys WHERE first_certificate_at IS NULL OR last_certificate_at IS NULL OR certificate_until IS NULL;")
    op.execute("ALTER TABLE agent_own_keys DROP COLUMN IF EXISTS last_signed_in_at, DROP COLUMN IF EXISTS signed_in_at, DROP COLUMN IF EXISTS held_at;")
    for name in _TIMES:
        op.execute(f"ALTER TABLE agent_own_keys ALTER COLUMN {name} SET NOT NULL;")
