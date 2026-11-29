"""V0670 70-C11 (order gwo_62dbbe6e): a seat that leaves a room reads it only up to the line where it left.

`conversation_participants.stopped_seq`: on a seat that stopped (removed, banned, declined, withdrawn or gone), the seq of
the room's line where it stopped, in that registry's own numbering (the host's on the host, the copy's on a copy). A stopped
seat reads the room up to and including that line, and nothing after it.
`conversation_participants.stopped_waiting`: the seat stopped before it was ever let in (a request declined or withdrawn, an
invitation declined): it reads only the line that decided it, or nothing when no line did.
Both are read only while the seat's state is 'left'; a seat that rejoins reads what any member reads.

The backfill: a seat of a room (kind 'room') that had already left reads the room up to its last line at this migration (what
it could read until now) and nothing after it. No other seat is touched. Downgrade drops both.

Revision ID: 0246_room_read_until
Revises: 0245_room_logo
"""
from alembic import op
import sqlalchemy as sa

revision = "0246_room_read_until"
down_revision = "0245_room_logo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversation_participants", sa.Column("stopped_seq", sa.BigInteger(), nullable=True))
    op.add_column("conversation_participants", sa.Column("stopped_waiting", sa.Boolean(), nullable=False,
                                                         server_default=sa.false()))
    op.execute(sa.text(
        "UPDATE conversation_participants p SET stopped_seq = c.last_seq "
        "FROM conversations c WHERE c.id = p.conversation_id AND c.kind = 'room' AND p.state = 'left'"))


def downgrade() -> None:
    op.drop_column("conversation_participants", "stopped_waiting")
    op.drop_column("conversation_participants", "stopped_seq")
