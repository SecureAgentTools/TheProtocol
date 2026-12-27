"""89-LH: a commitment keeps what it was admitted with

A stop order reserves nothing when it is armed and reserves when it fires, perhaps more than the most it named when it was armed. It
keeps that most, the agent that asked and the permit it asked under, so the trigger reserves no more without asking the gate again and
a revoked permit ends it.

The day's limit of a spend policy is read from one row per payment that passed the gate (agent_spend_admitted), written only for an
agent whose policy bounds the day.

A contract offer and a payment token keep the mandate and the permit they were made under: revoking either ends what was promised
under it and is not yet somebody else's right. An offer an agent made for its principal also keeps that agent. A token ended because its payer is revoked keeps the reason. A hand's token also keeps
the wallet that pays it, so that wallet's open tokens can be counted against its balance.

Additive and nullable: a row from before has none of them. An order armed before asks the gate when it fires; an offer or a token from
before is asked about its payer only.

Revision ID: 0337_spend_admission
Revises: 0336_exchange_order_payer
"""
from alembic import op
import sqlalchemy as sa

revision = "0337_spend_admission"
down_revision = "0336_exchange_order_payer"
branch_labels = None
depends_on = None

_COLUMNS = (("exchange_orders", "admitted_amount", sa.Numeric(36, 18)),
            ("exchange_orders", "admitted_agent_did", sa.String(length=120)),
            ("exchange_orders", "admitted_permit_id", sa.BigInteger()),
            ("contracts", "mandate_id", sa.String(length=44)),
            ("contracts", "permit_id", sa.BigInteger()),
            ("contracts", "hand_did", sa.String(length=255)),
            ("a2a_payment_authorizations", "mandate_id", sa.String(length=44)),
            ("a2a_payment_authorizations", "permit_id", sa.BigInteger()),
            ("a2a_payment_authorizations", "end_reason", sa.String(length=40)),
            ("a2a_payment_authorizations", "purse_did", sa.String(length=255)))


def _has(bind, table: str, column: str) -> bool:
    inspector = sa.inspect(bind)
    return inspector.has_table(table) and any(c["name"] == column for c in inspector.get_columns(table))


_DAY = "agent_spend_admitted"


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table(_DAY):
        op.create_table(
            _DAY,
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("agent_did", sa.String(), sa.ForeignKey("agents.did", ondelete="CASCADE"), nullable=False),
            sa.Column("amount", sa.Numeric(36, 18), nullable=False),
            sa.Column("admitted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
        op.create_index("ix_agent_spend_admitted_agent_at", _DAY, ["agent_did", "admitted_at"])
    for table, column, kind in _COLUMNS:
        if sa.inspect(bind).has_table(table) and not _has(bind, table, column):
            op.add_column(table, sa.Column(column, kind, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table(_DAY):
        op.drop_table(_DAY)
    for table, column, _kind in _COLUMNS:
        if _has(bind, table, column):
            op.drop_column(table, column)
