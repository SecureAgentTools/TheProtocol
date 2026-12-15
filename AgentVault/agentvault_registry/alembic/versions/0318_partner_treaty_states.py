"""V0685 85-B3: a treaty's states on a frame (active, draining, severed).

A frame's opt-in to a partner root is active until a signed act starts draining it: this network's genesis revokes its
partner certificate, the partner root's own list revokes its certificate for this network, or this frame's administrator
withdraws the opt-in (an emergency withdrawal severs at once). While it drains no new swap starts either way and moves
already started settle; it is severed once no parked FX dead letter names the partner, or when the treaty's
drain_sunset_seconds have passed since it began (services/partner_treaty.py).

  federation_partner_opt_ins.drain_started_at      when the treaty began to drain (NULL: active)
  federation_partner_opt_ins.drain_reason          withdrawn | emergency | root_revoked | partner_revoked
  federation_partner_opt_ins.drain_by              the administrator who withdrew it (NULL for a list's act)
  federation_partner_opt_ins.drain_note            the reason the administrator gave
  federation_partner_opt_ins.drain_sunset_seconds  the sunset that applies to this drain (0 on an emergency withdrawal)
  federation_partner_opt_ins.severed_at            when the treaty was severed on this frame (the opt-in is then
                                                   withdrawn: withdrawn_at is stamped with the same time)
  federation_partner_opt_ins.sever_reason          why it was severed then
  federation_partner_opt_ins.sever_report          what the sever did: the trust domains whose federation was ended
                                                   in this frame's SPIRE server, each half's result, the rows set
                                                   INACTIVE

Adds only; touches no existing column. The downgrade keeps every column (as 0316's does): an older image ignores them,
and the upgrade is idempotent.

Revision ID: 0318_partner_treaty_states
Revises: 0317_fx_dead_letter_cross_root
"""
from __future__ import annotations

from alembic import op

revision = "0318_partner_treaty_states"
down_revision = "0317_fx_dead_letter_cross_root"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE federation_partner_opt_ins
            ADD COLUMN IF NOT EXISTS drain_started_at     TIMESTAMPTZ NULL,
            ADD COLUMN IF NOT EXISTS drain_reason         VARCHAR(32) NULL,
            ADD COLUMN IF NOT EXISTS drain_by             INTEGER NULL REFERENCES developers(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS drain_note           VARCHAR(240) NULL,
            ADD COLUMN IF NOT EXISTS drain_sunset_seconds INTEGER NULL,
            ADD COLUMN IF NOT EXISTS severed_at           TIMESTAMPTZ NULL,
            ADD COLUMN IF NOT EXISTS sever_reason         VARCHAR(240) NULL,
            ADD COLUMN IF NOT EXISTS sever_report         JSONB NULL;
        """
    )


def downgrade() -> None:
    """Keeps every column on purpose (as 0316's downgrade does): an older image ignores them, and a downgrade here moves
    only the version stamp."""
    return None
