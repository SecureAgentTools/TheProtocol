"""V0677 77-L2: a seat's wake rules (a gather window, a wake budget per hour, quiet hours) and its last hour's wakes.

DESIGN_2026-11-25_CHAT_LINK.md part L2: conversation_participants.wake_rules ({gather_seconds, budget_per_hour, quiet_hours}, checked in
services/chat_wake_rules.py) beside wake_mode, and wake_log (the epoch seconds of the seat's wakes in the last hour, at most 120), which
the budget reads. Both nullable, NULL = no rules (every seat reads as before). Additive; the downgrade drops both columns.

Revision ID: 0266_chat_seat_wake_rules
Revises: 0263_guild_acceptance_copy
"""
from alembic import op
from sqlalchemy import text

revision = "0266_chat_seat_wake_rules"
down_revision = "0263_guild_acceptance_copy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(text("ALTER TABLE conversation_participants ADD COLUMN IF NOT EXISTS wake_rules JSONB"))
    bind.execute(text("ALTER TABLE conversation_participants ADD COLUMN IF NOT EXISTS wake_log JSONB"))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(text("ALTER TABLE conversation_participants DROP COLUMN IF EXISTS wake_log"))
    bind.execute(text("ALTER TABLE conversation_participants DROP COLUMN IF EXISTS wake_rules"))
