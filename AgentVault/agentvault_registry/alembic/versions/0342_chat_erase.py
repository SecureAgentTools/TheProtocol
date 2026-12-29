"""V0690 90-ER: a line of a room can be erased for good.

chat_messages.erased_at: when; erased_by: the principal's key; erased_as: in which capacity ('author', 'owner' or 'admin',
kept because a room's owner can change); erase_reason: one of five words, never a typed text (services/chat_erase.py).

Adds only; a row without them is a line that was not erased. The downgrade keeps them on purpose (as 0338's does): an
older image ignores them.

Revision ID: 0342_chat_erase
Revises: 0341_room_doors
"""
from alembic import op

revision = "0342_chat_erase"
down_revision = "0341_room_doors"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS erased_at TIMESTAMPTZ")
    op.execute("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS erased_by VARCHAR(320)")
    op.execute("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS erased_as VARCHAR(8)")
    op.execute("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS erase_reason VARCHAR(16)")


def downgrade() -> None:
    pass
