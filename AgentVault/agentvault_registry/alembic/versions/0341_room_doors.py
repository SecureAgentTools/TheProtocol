"""V0690 90-RM: rooms other people can use.

chat_room_invites: a link into a room hosted here that seats one person or agent, within seven days (services/chat_room_links);
the secret is stored as its sha256 only.
conversations.who_may_invite: 'operators' (the owner and moderators, as every room did before) or 'members'; listed: the
owner lets the search show the room; offered_owner_key and offered_at: the member the owner offers the room to.
conversation_participants.veiled: a seat its member never sees (an invitation their own rules refused).

Adds only; every new column has the value the room had before. The downgrade keeps them on purpose (as 0338's does): an older
image ignores them.

Revision ID: 0341_room_doors
Revises: 0340_guild_awarded_price
"""
from alembic import op

revision = "0341_room_doors"
down_revision = "0340_guild_awarded_price"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS chat_room_invites ("
        "id VARCHAR(36) PRIMARY KEY, "
        "conversation_id VARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, "
        "secret_sha256 VARCHAR(64) NOT NULL, "
        "made_by VARCHAR(320) NOT NULL, "
        "made_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "ends_at TIMESTAMPTZ NOT NULL, "
        "used_by VARCHAR(320) NULL, "
        "used_at TIMESTAMPTZ NULL, "
        "revoked_at TIMESTAMPTZ NULL, "
        "CONSTRAINT uq_chat_room_invites_secret UNIQUE (secret_sha256))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_chat_room_invites_conversation_id ON chat_room_invites (conversation_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_chat_room_invites_made_by ON chat_room_invites (made_by)")
    op.execute("ALTER TABLE IF EXISTS conversations ADD COLUMN IF NOT EXISTS who_may_invite VARCHAR(10) NOT NULL DEFAULT 'operators'")
    op.execute("ALTER TABLE IF EXISTS conversations ADD COLUMN IF NOT EXISTS listed BOOLEAN NOT NULL DEFAULT false")
    op.execute("ALTER TABLE IF EXISTS conversations ADD COLUMN IF NOT EXISTS offered_owner_key VARCHAR(320) NULL")
    op.execute("ALTER TABLE IF EXISTS conversations ADD COLUMN IF NOT EXISTS offered_at TIMESTAMPTZ NULL")
    op.execute("ALTER TABLE IF EXISTS conversation_participants ADD COLUMN IF NOT EXISTS veiled BOOLEAN NOT NULL DEFAULT false")


def downgrade() -> None:
    pass
