"""V0677 77-MU (order gwo_909b40ccf2f0653f660d6df1): the model usage an order consumed, as its worker reports it at submit.

`guild_work_orders.model_usage` (JSONB, null until a worker reports one): {amount, unit, model, effort?}, written by the submit routes
(local, federated and through the cross-registry proxy) and read by the order's reads and its room card. Optional, never a condition of payment.

Revision ID: 0261_guild_order_model_usage
Revises: 0260_card_asset_kind_regulator
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0261_guild_order_model_usage"
down_revision = "0260_card_asset_kind_regulator"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("guild_work_orders", sa.Column("model_usage", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("guild_work_orders", "model_usage")
