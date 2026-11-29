"""V0678 77-L7 (DESIGN_2026-11-25_CHAT_LINK.md, part L7; session-lead's word, work room 2565): the room rule "no secrets".

`conversations.no_secrets`: while true, the registry that hosts the room refuses a line or an edit whose text is shaped like a
credential (services/chat_secrets.py), judged in organization rooms and rooms only. Every conversation that exists keeps it off
(the column is added with false); every conversation made after it is on (the default then becomes true), so nothing posted before
changes meaning and every new room starts with the rule. The room's owner switches it, signed in, on the host.

Additive; rolling back drops the column (the rule then judges nothing). The two-step rule applies as for every additive revision.
Numbered 0289 by the V0678 lanes (sessionlogs2026/orders_v0678/MIGRATIONS_AND_LANES_V0678.md); chained here on 77-L5's 0288; the
V0678 cut re-chains it.

Revision ID: 0289_chat_no_secrets
Revises: 0288_chat_room_roles
"""
from alembic import op
import sqlalchemy as sa

revision = "0289_chat_no_secrets"
down_revision = "0288_chat_room_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("no_secrets", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.alter_column("conversations", "no_secrets", server_default=sa.true())


def downgrade() -> None:
    op.drop_column("conversations", "no_secrets")
