"""0340: the awarded price is the order's amount, and a named worker's bid can be the award (V0690 90-GP)

guild_work_orders.posted_bounty: what the order was posted at, written only when it is awarded below that (bounty then holds the awarded price,
and the difference goes back to the poster). guild_work_orders.award_to_intended: the poster's flag that the bid of the named worker, at or
under the amount, is the award.

And two repairs for the versions of an agent: version holds 64 characters, as the request that writes it allows, and rollback_count starts at 0
(an empty count plus one stayed empty).

Revision ID: 0340_guild_awarded_price
Revises: 0339_open_transfers
"""
from alembic import op
import sqlalchemy as sa

revision = "0340_guild_awarded_price"
down_revision = "0339_open_transfers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("guild_work_orders", sa.Column("posted_bounty", sa.Numeric(30, 10), nullable=True))
    op.add_column("guild_work_orders", sa.Column("award_to_intended", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.alter_column("agent_versions", "version", existing_type=sa.String(20), type_=sa.String(64), existing_nullable=False)
    op.execute("UPDATE agent_versions SET rollback_count = 0 WHERE rollback_count IS NULL")
    op.alter_column("agent_versions", "rollback_count", existing_type=sa.Integer(), server_default=sa.text("0"))


def downgrade() -> None:
    op.alter_column("agent_versions", "rollback_count", existing_type=sa.Integer(), server_default=None)
    op.alter_column("agent_versions", "version", existing_type=sa.String(64), type_=sa.String(20), existing_nullable=False)
    op.drop_column("guild_work_orders", "award_to_intended")
    op.drop_column("guild_work_orders", "posted_bounty")
