"""V0670 70-C9 (order gwo_30073540709833a1f37853cd): a member of another registry shows its home's public identity.

`conversation_participants.remote_identity` (JSONB, nullable): on a seat of a member on ANOTHER registry, the public identity its OWN home states for it
(its flare tier and the encirclement it equipped: the fields the console's avatar takes), kept with its name. Stated by the member's home only (the host keeps
what a member's home says about that member and refuses a block a registry states for a principal of another registry); a copy keeps what the host forwards.
NULL for local seats and for a member nobody stated an identity for. Downgrade drops it.

Revision ID: 0247_remote_identity
Revises: 0246_room_read_until
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0247_remote_identity"
down_revision = "0246_room_read_until"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversation_participants", sa.Column("remote_identity", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversation_participants", "remote_identity")
