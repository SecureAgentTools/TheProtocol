"""F8: a parked FX route keeps the deposit reference it carried

A passport buy from another registry is funded by its buyer's own send, which carries the message `agdep:<order id>`. The route's last leg
now carries that reference after its own name (`fxroute:<route>:egress agdep:<order>`), and so must a delivery the keeper makes later for
a route that was parked: the dead-letter row keeps the reference so the re-delivery pays with the same text under the same key.

Additive and nullable: a row written before this, or for a route that carried no reference, has none and is delivered as before.

Revision ID: 0334_fx_dead_letter_memo
Revises: 0333_anp_kept_key
"""
from alembic import op
import sqlalchemy as sa

revision = "0334_fx_dead_letter_memo"
down_revision = "0333_anp_kept_key"
branch_labels = None
depends_on = None


def _has_column(bind) -> bool:
    inspector = sa.inspect(bind)
    return inspector.has_table("fx_route_dead_letters") and any(c["name"] == "memo" for c in inspector.get_columns("fx_route_dead_letters"))


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("fx_route_dead_letters") and not _has_column(bind):
        op.add_column("fx_route_dead_letters", sa.Column("memo", sa.String(length=64), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        op.drop_column("fx_route_dead_letters", "memo")
