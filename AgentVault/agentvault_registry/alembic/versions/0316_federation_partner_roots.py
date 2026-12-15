"""V0685 85-B1: partner roots, the licence layer.

Two networks with separate genesis roots recognise each other by partner certificates: each genesis signs one naming the
other root (services/federation_licence.py). A frame accepts the other root's frames only when its own administrator
opted in to that root.

  federation_partner_opt_ins     this frame's opt-ins, one live row per partner root (its genesis trust domain and the
                                 hash of its genesis certificate); a withdrawal stamps the row, never deletes it
  federation_licence_lists       the newest verified licence list per issuer (this network's genesis, each partner
                                 root), kept so every worker reads the same lists and a partner root's list can be
                                 served to this frame's peers: the signed document as received, its signed time, when it
                                 was verified here
  federation_licence_certs.terms the terms document a partner certificate's hash binds (a genesis keeps it beside the
                                 certificate it issued)
  frame_invitations.initiator_licence_root_list   the initiator root's signed licence list, carried with an invitation
                                 from a partner root's frame

Adds only; touches no existing column. The downgrade keeps every table and column, as 0182's does: they hold signed
documents an older image ignores, and the upgrade is idempotent.

Revision ID: 0316_federation_partner_roots
Revises: 0315_gate_pass_once
"""
from __future__ import annotations

from alembic import op

revision = "0316_federation_partner_roots"
down_revision = "0315_gate_pass_once"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS federation_partner_opt_ins (
            id                    SERIAL PRIMARY KEY,
            partner_trust_domain  VARCHAR(255) NOT NULL,
            partner_genesis_hash  VARCHAR(64) NOT NULL,
            opted_in_by           INTEGER NULL REFERENCES developers(id) ON DELETE SET NULL,
            opted_in_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
            withdrawn_by          INTEGER NULL REFERENCES developers(id) ON DELETE SET NULL,
            withdrawn_at          TIMESTAMPTZ NULL,
            withdrawn_reason      VARCHAR(240) NULL
        );
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_federation_partner_opt_ins_live "
        "ON federation_partner_opt_ins (partner_trust_domain) WHERE withdrawn_at IS NULL;"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS federation_licence_lists (
            id                   SERIAL PRIMARY KEY,
            issuer_trust_domain  VARCHAR(255) NOT NULL,
            jws                  TEXT NOT NULL,
            generated_at         TIMESTAMPTZ NOT NULL,
            verified_at          TIMESTAMPTZ NOT NULL,
            source               VARCHAR(255) NULL,
            updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_federation_licence_lists_issuer UNIQUE (issuer_trust_domain)
        );
        """
    )
    op.execute("ALTER TABLE federation_licence_certs ADD COLUMN IF NOT EXISTS terms JSONB NULL;")
    op.execute("ALTER TABLE frame_invitations ADD COLUMN IF NOT EXISTS initiator_licence_root_list TEXT NULL;")


def downgrade() -> None:
    """Keeps every table and column on purpose (as 0182's downgrade does): an older image ignores them, and a downgrade
    here moves only the version stamp."""
    return None
