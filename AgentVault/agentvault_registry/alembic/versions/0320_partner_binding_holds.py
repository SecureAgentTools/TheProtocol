"""V0685 85-B3X: the holds that switch the issuer binding on before a partner's bundle is imported.

Before the invitation rail (approve, finalize) or the host script imports the bundle of a frame of a partner root into
this frame's SPIRE server, it keeps a hold for that frame's trust domain here (services/partner_binding). Every worker
reads the holds at most PARTNER_BINDING_READ_SECONDS apart (core/mtls_auth) and, while any is held, counts a forwarded
certificate only under a CA its own trust domain's bundle holds, as SPIRE delivered it. A hold is never removed.

  federation_partner_binding_holds.trust_domain   the partner frame's trust domain (one row each; the first hold kept)
  federation_partner_binding_holds.partner_root   the partner root it was judged a frame of (NULL: not told)
  federation_partner_binding_holds.site           what kept it (approve, finalize, script: the host script's route)
  federation_partner_binding_holds.held_by        the administrator, when one asked
  federation_partner_binding_holds.held_at        when it was kept

Adds a table only. The downgrade keeps it (as 0316's does): an older image ignores it, and the upgrade is idempotent.

Revision ID: 0320_partner_binding_holds
Revises: 0319_peer_partner_root
"""
from __future__ import annotations

from alembic import op

revision = "0320_partner_binding_holds"
down_revision = "0319_peer_partner_root"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS federation_partner_binding_holds (
            trust_domain  VARCHAR(255) PRIMARY KEY,
            partner_root  VARCHAR(255) NULL,
            site          VARCHAR(32)  NOT NULL,
            held_by       INTEGER NULL REFERENCES developers(id) ON DELETE SET NULL,
            held_at       TIMESTAMPTZ  NOT NULL DEFAULT now()
        );
        """
    )


def downgrade() -> None:
    """Keeps the table on purpose (as 0316's downgrade does): an older image ignores it, and a downgrade here moves only
    the version stamp."""
    return None
