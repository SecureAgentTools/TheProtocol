"""V0678 77-L5 (DESIGN_2026-11-25_CHAT_LINK.md, part L5): roles in a room.

`chat_room_roles`: one row per holder of a role label in a room (an organization room or a room hosted here), in the order its
owner set (position): a line that @-names the label mentions its holders at posting (services/chat_room_roles.py, the one writer;
services/chat_mentions.py reads it into the roster). Set by the room's owner, signed in; a copy of a room hosted elsewhere keeps
none (its host's lines arrive with their mentions resolved). Nothing moves a unit.

Additive; rolling back drops the table and every role in it (a line then names the word's holders no more: a mention is never an
error). The two-step rule applies as for every additive revision (downgrade first from an image that has it, then the older image).
Numbered 0288 by the V0678 lanes (session-lead, work room 2565: 0283 to 0287 are session-code's held parts), chained here on this
branch's head (V0677's 0282); the V0678 cut re-chains it.

Revision ID: 0288_chat_room_roles
Revises: 0287_trust_fold_marks
"""
from alembic import op
import sqlalchemy as sa

revision = "0288_chat_room_roles"
down_revision = "0287_trust_fold_marks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_room_roles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("member_key", sa.String(255), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("set_by_developer_id", sa.Integer(), sa.ForeignKey("developers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("conversation_id", "role", "member_key", name="uq_chat_room_roles_holder"),
    )
    op.create_index("ix_chat_room_roles_conversation", "chat_room_roles", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_chat_room_roles_conversation", table_name="chat_room_roles")
    op.drop_table("chat_room_roles")
