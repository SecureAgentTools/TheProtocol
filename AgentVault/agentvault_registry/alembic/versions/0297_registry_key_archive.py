"""0297 — a retired signing key stays available to verify what it signed (V0678 78-JA, order gwo_a0ddc184e7eacd6d5624fd64).

registry_signing_keys gains three columns and loses one constraint:
- retired_at: when a rotation retired the key, the end of its window (/.well-known/registry-jwks-archive.json publishes every
  retired key with its window, from its first signature to its retirement);
- revoked_at and revoked_reason: a key revoked for compromise is published as revoked and verifies nothing;
- private_pem_encrypted becomes nullable: a retired card key's private half is removed at retirement, so it signs nothing again.

Backfill, both idempotent:
- retired_at of every row a rotation retired (expires_at set): the created_at of the next key of the same identity, which that
  rotation minted in the same transaction; failing that, expires_at minus the rotation's 7-day grace.
- the private half of every retired REGISTRY CARD key (a spiffe:// identity, rotated only by registry_card_keystore) is
  removed. Nothing loads a retired row (every signer takes the current one). The OAuth and web push rows keep theirs: their
  keystores are their own. Measured read-only on 2026-11-28 before this was written: the sandbox holds retired card keys
  (Sandbox Alpha 231, sbxalphaop 112, sbxbetaop 67, Sandbox Beta none); production holds none (EU, ASIA and the four operators
  never rotated), so on production this removes nothing, and the sandbox, which rolls first, is where it acts.

Downgrade drops the three columns. A removed private half cannot come back: NOT NULL returns with '' in its place, which no
signer reads (a retired row is never loaded).
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0297_registry_key_archive"
down_revision: Union[str, Sequence[str], None] = "0296_chat_approval_amendments"
branch_labels = None
depends_on = None

ADD_COLUMNS = (
    "ALTER TABLE registry_signing_keys ADD COLUMN IF NOT EXISTS retired_at TIMESTAMPTZ NULL",
    "ALTER TABLE registry_signing_keys ADD COLUMN IF NOT EXISTS revoked_at TIMESTAMPTZ NULL",
    "ALTER TABLE registry_signing_keys ADD COLUMN IF NOT EXISTS revoked_reason VARCHAR(200) NULL",
    "ALTER TABLE registry_signing_keys ALTER COLUMN private_pem_encrypted DROP NOT NULL",
)

BACKFILL_RETIRED_AT = (
    "UPDATE registry_signing_keys k SET retired_at = COALESCE("
    " (SELECT n.created_at FROM registry_signing_keys n"
    "   WHERE n.registry_spiffe_id = k.registry_spiffe_id AND n.rotation_seq = k.rotation_seq + 1),"
    " k.expires_at - interval '7 days') "
    "WHERE k.expires_at IS NOT NULL AND k.retired_at IS NULL"
)

REMOVE_RETIRED_PRIVATE_HALVES = (
    "UPDATE registry_signing_keys SET private_pem_encrypted = NULL "
    "WHERE expires_at IS NOT NULL AND registry_spiffe_id LIKE 'spiffe://%' AND private_pem_encrypted IS NOT NULL"
)


def upgrade() -> None:
    for sql in ADD_COLUMNS:
        op.execute(text(sql))
    op.execute(text(BACKFILL_RETIRED_AT))
    op.execute(text(REMOVE_RETIRED_PRIVATE_HALVES))


def downgrade() -> None:
    op.execute(text("UPDATE registry_signing_keys SET private_pem_encrypted = '' WHERE private_pem_encrypted IS NULL"))
    op.execute(text("ALTER TABLE registry_signing_keys ALTER COLUMN private_pem_encrypted SET NOT NULL"))
    op.execute(text("ALTER TABLE registry_signing_keys DROP COLUMN IF EXISTS revoked_reason"))
    op.execute(text("ALTER TABLE registry_signing_keys DROP COLUMN IF EXISTS revoked_at"))
    op.execute(text("ALTER TABLE registry_signing_keys DROP COLUMN IF EXISTS retired_at"))
