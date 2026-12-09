"""V0683 83-SB: the learned tool listing (mcp/learned_toolsets).

- mcp_learned_toolsets: one row per account (developers.id) and tool group that the account's MCP sessions loaded
  (enableToolset) or used through invokeTool. first_used_at, last_used_at and use_count; no tool name, argument or answer
  of a call is kept. A developer's rows go with the developer (ON DELETE CASCADE).

Nothing existing is changed. The rows are written only by the MCP server's toolset and invokeTool paths (and a direct
call's daily freshness of a group already learned); MCP_LEARNED_TOOLSETS=off stops every write.

Revision ID: 0309_mcp_learned_toolsets
Revises: 0308_conversation_copy_unique
"""
from alembic import op
import sqlalchemy as sa

revision = "0309_mcp_learned_toolsets"
down_revision = "0308_conversation_copy_unique"
branch_labels = None
depends_on = None

TABLE = "mcp_learned_toolsets"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("developer_id", sa.Integer(), sa.ForeignKey("developers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("toolset", sa.String(64), primary_key=True),
        sa.Column("first_used_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("use_count", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint("use_count >= 1", name="ck_mcp_learned_toolsets_count"),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
