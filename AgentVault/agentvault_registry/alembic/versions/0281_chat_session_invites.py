"""V0677 77-SI (order gwo_d29abaeaa6f42c89cf63ff57; DESIGN_2026-11-25_CHAT_LINK.md, part 4 "Add a session"): session invites.

`chat_session_invites`: one row per single-use invite an agent's owner issued, signed in, for the console's "Add a session"; the runner's
`tp-chat init --invite` redeems it with the agent's own token, and it seats that agent in the named rooms where their own rule seats it
(services/chat_session_invites.py, the one writer). The invite itself is never stored: token_sha256 is its sha256, unique. Each row names
the agent, the issuing developer and the token version of the session it was issued from, the role, the rooms (conversation ids, JSON),
when it expires (15 minutes after issue) and when it was redeemed (once; NULL while unused). Nothing moves a unit.

Additive; rolling back drops the table and every invite in it (an unused one then redeems nothing: 404). The two-step rule applies as for
every additive revision (downgrade first from an image that has it, then the older image). Numbered 0281 by the V0677 lanes
(sessionlogs2026/orders_v0677/MIGRATIONS_AND_LANES_V0677.md) and chained here on this branch's head; the V0677 cut re-chains it.

Revision ID: 0281_chat_session_invites
Revises: 0279_ledger_probe_policy
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0281_chat_session_invites"
down_revision = "0279_ledger_probe_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_session_invites",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("token_sha256", sa.String(64), nullable=False),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("issuer_developer_id", sa.Integer(), sa.ForeignKey("developers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("issuer_token_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("rooms", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_sha256", name="uq_chat_session_invites_token"),
    )
    op.create_index("ix_chat_session_invites_issuer", "chat_session_invites", ["issuer_developer_id"])


def downgrade() -> None:
    op.drop_index("ix_chat_session_invites_issuer", table_name="chat_session_invites")
    op.drop_table("chat_session_invites")
