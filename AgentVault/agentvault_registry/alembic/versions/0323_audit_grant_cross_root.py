"""V0686 86-AG: an audit grant to an auditor on a frame of a partner root carries the treaty's cross-root stamp.

audit_grants and audit_grant_reads gain one nullable column each:
- cross_root: the stamp {home_root, host_root, treaty, governing_policy} of the act (host_root: this network's root, the root of the frame
  that hosts the grant; home_root: the auditor's home root; treaty: the hash of this network's partner certificate for that root;
  governing_policy: "host_frame"), written at issue (services/audit_grants.issue) and copied onto each read's log row. NULL on every grant
  and read that does not cross roots, and on every row written before.

Adds only; writes nothing into existing rows. The downgrade keeps the columns on purpose (as 0317's does): an older image ignores them, and
they are the only record under which treaty a read of another network's auditor was served, so a rollback and a later upgrade keep them.

Revision ID: 0323_audit_grant_cross_root
Revises: 0322_peer_card_identity
"""
from alembic import op

revision = "0323_audit_grant_cross_root"
down_revision = "0322_peer_card_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE audit_grants ADD COLUMN IF NOT EXISTS cross_root JSONB NULL;")
    op.execute("ALTER TABLE audit_grant_reads ADD COLUMN IF NOT EXISTS cross_root JSONB NULL;")


def downgrade() -> None:
    """Keeps the columns on purpose (see the module docstring)."""
