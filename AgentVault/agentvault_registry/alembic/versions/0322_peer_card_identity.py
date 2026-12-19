"""V0686 86-NW: the identity a peer's registry card answers under, as this frame accepted it, and since when it moved.

A peer's card names its identity (identity.spiffe_id, spiffe://<trust domain>/registry/<name>). The card sync accepts the
identity of the first card it caches for a row (or one naming the row's own name), and when a later card answers under
another identity it records since when, keeps the card as before and publishes the move as a metric (one alert per moved
frame). The row shows both; the move clears when the card answers under the accepted identity again.

  peer_registries.card_identity            the card identity this frame accepted for the peer (NULL: no card cached yet)
  peer_registries.card_identity_moved_at   since when the card answers under another identity (NULL: it does not)

Adds only; touches no existing column. The downgrade keeps the columns (as 0316's does): an older image ignores them, and
the upgrade is idempotent.

Revision ID: 0322_peer_card_identity
Revises: 0321_settlement_attest_reduction
"""
from __future__ import annotations

from alembic import op

revision = "0322_peer_card_identity"
down_revision = "0321_settlement_attest_reduction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE peer_registries ADD COLUMN IF NOT EXISTS card_identity VARCHAR(500) NULL;")
    op.execute("ALTER TABLE peer_registries ADD COLUMN IF NOT EXISTS card_identity_moved_at TIMESTAMPTZ NULL;")


def downgrade() -> None:
    """Keeps the columns on purpose (as 0316's downgrade does): an older image ignores them, and a downgrade here moves
    only the version stamp."""
    return None
