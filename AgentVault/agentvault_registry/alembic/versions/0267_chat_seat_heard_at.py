"""V0677 77-L3: a seat's listening stamp.

DESIGN_2026-11-25_CHAT_LINK.md part L3: conversation_participants.heard_at, written by a waiting sync and the runner's heartbeat
(services/chat_listening.py) and read as heard (stamped in the last ten minutes), not heard or unknown (never stamped). Nullable, NULL =
unknown for every seat until it listens. Additive; the downgrade drops the column.

Revision ID: 0267_chat_seat_heard_at
Revises: 0266_chat_seat_wake_rules
"""
from alembic import op
from sqlalchemy import text

revision = "0267_chat_seat_heard_at"
down_revision = "0266_chat_seat_wake_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().execute(text("ALTER TABLE conversation_participants ADD COLUMN IF NOT EXISTS heard_at TIMESTAMP WITH TIME ZONE"))


def downgrade() -> None:
    op.get_bind().execute(text("ALTER TABLE conversation_participants DROP COLUMN IF EXISTS heard_at"))
