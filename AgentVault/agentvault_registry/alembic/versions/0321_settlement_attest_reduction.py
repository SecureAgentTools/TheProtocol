"""V0685 85-SR: the attestation reduction of a slash, kept on the settlement the defendant's home records.

A cross-registry slash request may name the attestations its dispute cites. The defendant's home checks each against its
own records, computes what they take off the slash (crud/attestation), and keeps it here: the mode it was computed under
(shadow records it, enforce applies it), the attestations cited and counted, the factor, and the amount before and after.

  cross_registry_settlements.attestation_reduction   JSON, NULL while no attestation was cited or the mode is off

Adds one nullable column. The downgrade keeps it (as 0316's does): an older image ignores it, and the upgrade is
idempotent.

Revision ID: 0321_settlement_attest_reduction
Revises: 0320_partner_binding_holds
"""
from __future__ import annotations

from alembic import op

revision = "0321_settlement_attest_reduction"
down_revision = "0320_partner_binding_holds"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE cross_registry_settlements ADD COLUMN IF NOT EXISTS attestation_reduction JSON NULL")


def downgrade() -> None:
    """Keeps the column on purpose (as 0316's downgrade does): an older image ignores it, and a downgrade here moves only
    the version stamp."""
    return None
