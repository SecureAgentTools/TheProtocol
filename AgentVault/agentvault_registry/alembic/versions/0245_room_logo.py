"""V0670 70-C6 (order gwo_d70b46ba): a room's logo of its own, hosted like an organization's.

`chat_room_logos`: one row per room this registry HOSTS that has its own logo, the bytes served from this registry's own
origin (GET /api/v1/chat/rooms/{id}/logo), as an organization's logo is (organization_logos, V0657: a logo address on
another host is never shown, so no viewer's browser calls a third party). PNG or JPEG, at most 256 KB, one writer: the
room's owner on the host (PUT /api/v1/chat/rooms/{id}/logo; clear_logo).
`conversations.logo_url`: on a COPY of a room another registry hosts, the address of the logo that host shows for it (its
own, else its organization's), on the host's own origin, as each delivery states it; NULL on every other conversation.
Downgrade drops both.

Revision ID: 0245_room_logo
Revises: 0244_room_agent_mtls
"""
from alembic import op
import sqlalchemy as sa

revision = "0245_room_logo"
down_revision = "0244_room_agent_mtls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_room_logos",
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("content_type", sa.String(32), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.add_column("conversations", sa.Column("logo_url", sa.String(500), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "logo_url")
    op.drop_table("chat_room_logos")
