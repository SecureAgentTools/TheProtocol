"""Batch B P2 (order C3, gwo_bcadd737): a cross-frame room names its members and its owner on every copy.

`conversation_participants.display_name` keeps a remote member's display name as its home states it on the wire (a
delivery's sender, the participant list, a join), so a thread read names a developer from another registry by name, not
by its address. `conversations.owner_key` keeps, on a mirror of a room, the developer behind the room's owner as the host
states it, so that developer's lines reach every member there as they do on the host. Both nullable, display and
routing only: nothing moves value. Downgrade drops both columns.

Revision ID: 0240_chat_room_names_owner
Revises: 0239_org_audit_events (written from 0238; the Batch B cut set it onto T6's 0239)
"""
from alembic import op
import sqlalchemy as sa

revision = "0240_chat_room_names_owner"
down_revision = "0239_org_audit_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversation_participants", sa.Column("display_name", sa.String(120), nullable=True))
    op.add_column("conversations", sa.Column("owner_key", sa.String(320), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "owner_key")
    op.drop_column("conversation_participants", "display_name")
