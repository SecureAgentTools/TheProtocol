"""V0685 85-B3: the partner root a peer row was recorded under.

When this frame federates with a frame of a partner root (the invitation rail's approve or finalize) or a cycle types a
peer's row partner, it records the root the verdict was judged under on the row. A treaty's sever finds the root's rows by
it first (services/partner_treaty.rows_of_root), so a row whose trust domain the partner's own list no longer names, and
whose card says nothing, is still found.

  peer_registries.partner_root   the partner root's trust domain (NULL: never recorded)

Adds only; touches no existing column. The downgrade keeps the column (as 0316's does): an older image ignores it, and the
upgrade is idempotent.

Revision ID: 0319_peer_partner_root
Revises: 0318_partner_treaty_states
"""
from __future__ import annotations

from alembic import op

revision = "0319_peer_partner_root"
down_revision = "0318_partner_treaty_states"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE peer_registries ADD COLUMN IF NOT EXISTS partner_root VARCHAR(255) NULL;")


def downgrade() -> None:
    """Keeps the column on purpose (as 0316's downgrade does): an older image ignores it, and a downgrade here moves only
    the version stamp."""
    return None
