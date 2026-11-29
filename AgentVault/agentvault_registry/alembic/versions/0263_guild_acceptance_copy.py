"""V0677 77-A1 (order gwo_4896314c8c1859832137d95b; DESIGN_2026-11-25_AGREED_TESTS.md, part A1): an order's agreed test, copied for lists.

The agreement and the verdicts live in the order's own event log (`test_agreed`, `test_verdict`, `test_not_measured`; services/acceptance.py),
as quantum's do. `guild_work_orders.acceptance_kind` (schema, hash_match, ci, attested) and `acceptance_state` (agreed, passed, failed,
not_measured) are only a copy for lists and filters, rebuilt from those events. Both null for every order that has no agreed test.

Revision ID: 0263_guild_acceptance_copy
Revises: 0262_party_relation
"""
from alembic import op
import sqlalchemy as sa

revision = "0263_guild_acceptance_copy"
down_revision = "0262_party_relation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("guild_work_orders", sa.Column("acceptance_kind", sa.String(16), nullable=True))
    op.add_column("guild_work_orders", sa.Column("acceptance_state", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("guild_work_orders", "acceptance_state")
    op.drop_column("guild_work_orders", "acceptance_kind")
