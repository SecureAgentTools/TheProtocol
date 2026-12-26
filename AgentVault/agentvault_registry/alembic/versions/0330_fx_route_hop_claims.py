"""V0688 88-LN: one claim per FX route a peer presents to this frame

A peer registry presents a route to this frame with a hop request (POST /fx/route-hop). The route engine pays, converts or refunds
from the frame's own transit account, so a request presented twice moved the transit account's money twice: a refund went to the
origin again, a delivery was paid again, whatever the first answer was. The claim is the one record of a route here: the first
presentation takes it (the route id is the key), a repeat from the same peer gets the first answer back and moves nothing, a repeat
while the first runs is refused, and a repeat from another peer is refused.

Revision ID: 0330_fx_route_hop_claims
Revises: 0329_pipeline_purchase_status
"""
from alembic import op
import sqlalchemy as sa

revision = "0330_fx_route_hop_claims"
down_revision = "0329_pipeline_purchase_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("fx_route_hop_claims"):
        return
    op.create_table(
        "fx_route_hop_claims",
        sa.Column("route_id", sa.String(length=64), primary_key=True),
        sa.Column("presenter", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("answer", sa.dialects.postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("fx_route_hop_claims"):
        op.drop_table("fx_route_hop_claims")
