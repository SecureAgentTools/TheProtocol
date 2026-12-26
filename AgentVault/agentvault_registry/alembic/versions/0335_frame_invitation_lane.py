"""V0688 87-FU2: frame_invitations.bundle_lane, the lane that admitted an invitation's bundle host at intake.

admin (a federation administrator sent it: internal addresses allowed), same_host (the sandbox's same-host lane: private ranges only) or
outside (everyone else: public addresses only). The approve and both finalize legs dial by the recorded lane instead of asking the name's
address again at the moment of the click. NULL on every row written before: read as outside.

Adds a column only. The downgrade keeps it on purpose (as 0324's and 0325's do): an older image ignores it.

Revision ID: 0335_frame_invitation_lane
Revises: 0334_fx_dead_letter_memo
"""
from alembic import op

revision = "0335_frame_invitation_lane"
down_revision = "0334_fx_dead_letter_memo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE frame_invitations ADD COLUMN IF NOT EXISTS bundle_lane VARCHAR(16) NULL;")


def downgrade() -> None:
    """Keeps the column on purpose (see the module docstring)."""
