"""V0674 74-AT (sessionlogs2026/DESIGN_2026-11-23_ROOM_COPY_ATTACHMENTS.md, option 4): files posted in a cross-registry room reach the room's
copies, fetched on first view over the federation lane, the host checking every fetch.

- `conversations.files_stay_on_host`: the room's owner keeps its files on its host; copies never fetch them (false: copies may).
- `chat_file_fetches`: the host's log of every fetch a copy asked for, served, refused or gone (ONE writer: services/chat_room_files.log_fetch).
  It names the asking identity and the peer row it was bound to, never the file's content; a refusal's reason is a fixed word.
- `ix_chat_msg_card_attachment`: the file a media card names, so a copy finds the line that carries a file it does not hold yet (a lookup by
  attachment id with no conversation in hand) without reading the whole message table.
A copy's fetched file is an ordinary chat_attachments row whose uploader_key is `host:<host registry>` (no column added there).
Downgrade drops all three.

Revision ID: 0257_room_files_on_copies
Revises: 0256_org_card_exports
"""
from alembic import op
import sqlalchemy as sa

revision = "0257_room_files_on_copies"
down_revision = "0256_org_card_exports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("files_stay_on_host", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.create_table(
        "chat_file_fetches",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("conversation_id", sa.String(36), nullable=True),
        sa.Column("attachment_id", sa.String(64), nullable=False),
        sa.Column("peer_identity", sa.String(500), nullable=True),
        sa.Column("peer_name", sa.String(255), nullable=True),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(32), nullable=True),
    )
    op.create_index("ix_chat_file_fetches_conv_at", "chat_file_fetches", ["conversation_id", "at"])
    op.create_index("ix_chat_file_fetches_at", "chat_file_fetches", ["at"])
    op.create_index("ix_chat_msg_card_attachment", "chat_messages", [sa.text("(card -> 'data' ->> 'attachment_id')")],
                    postgresql_where=sa.text("kind = 'card'"))


def downgrade() -> None:
    op.drop_index("ix_chat_msg_card_attachment", table_name="chat_messages")
    op.drop_index("ix_chat_file_fetches_at", table_name="chat_file_fetches")
    op.drop_index("ix_chat_file_fetches_conv_at", table_name="chat_file_fetches")
    op.drop_table("chat_file_fetches")
    op.drop_column("conversations", "files_stay_on_host")
