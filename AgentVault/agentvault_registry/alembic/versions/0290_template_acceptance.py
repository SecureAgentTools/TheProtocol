"""V0677 77-A10 (order gwo_ff6b2a3a229c1d58f275021f; DESIGN_2026-11-25_AGREED_TESTS.md, part A10): a template version carries its test.

`contract_template_versions.acceptance`: the version's agreed test for the work as a whole (theprotocol.acceptance/1 as the template names it;
services/work_types.py), inside the version's content hash. A milestone's own test rides in the milestones JSON the version already holds. Null
for every version written before this part, whose content hash is therefore computed exactly as before.
`guild_work_orders.template_version_id`: the version a Guild order was posted from (a library version's id, or a starter's
`starter:<name>/<n>`), a copy for reads and filters; the record is the `posted` event's `template` member. Null for every other order.

Revision ID: 0290_template_acceptance
Revises: 0289_chat_no_secrets
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0290_template_acceptance"
down_revision = "0289_chat_no_secrets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contract_template_versions", sa.Column("acceptance", postgresql.JSONB(), nullable=True))
    op.add_column("guild_work_orders", sa.Column("template_version_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("guild_work_orders", "template_version_id")
    op.drop_column("contract_template_versions", "acceptance")
