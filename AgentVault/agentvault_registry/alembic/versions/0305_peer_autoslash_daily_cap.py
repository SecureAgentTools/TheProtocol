"""V0682 82-S2 (#37): automatic slashing within a daily cap per peer.

peer_registries.auto_slash_daily_cap: what one peer's slash requests may take automatically in any 24 hours (NULL: the
peer's ceiling per request, auto_slash_max_avt). cross_registry_settlements.auto_approved: the request was taken by
auto-slash, without an administrator; the cap counts these rows. Existing settlements read false.

Revision ID: 0305_peer_autoslash_daily_cap
Revises: 0304_agent_suspension_source
"""
import sqlalchemy as sa
from alembic import op

revision = "0305_peer_autoslash_daily_cap"
down_revision = "0304_agent_suspension_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("peer_registries", sa.Column(
        "auto_slash_daily_cap", sa.Numeric(30, 6), nullable=True,
        comment="Most auto-slashed from this peer in any 24 hours (NULL = auto_slash_max_avt)"))
    op.add_column("cross_registry_settlements", sa.Column(
        "auto_approved", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("cross_registry_settlements", "auto_approved")
    op.drop_column("peer_registries", "auto_slash_daily_cap")
