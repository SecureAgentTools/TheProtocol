"""V0669 T1b (order gwo_4e6a7cce, session-code's review at room seq 6230): a contract template's purchase is claimed before
its money moves.

The purchase route (routers/contract_templates.py::purchase_template) wrote its receipt only after both legs had moved, so
a purchase whose payout failed after the deposit had no record: the buyer's retry was a new purchase, asked the spend
policy again (a one-time approval its first attempt used is gone, so it was refused while the price sat in the
treasury), and nothing claimed the legs (services/escrow.py: "Never add a money leg without a status claim in front of
it"). The route now takes the workflow template library's shape: the record is written 'pending' before the deposit, the
legs run from it, and it turns 'done' after the payout. Only 'done' rows count as bought (instantiate, a paid template's
terms).

contract_template_purchases gains status ('pending' or 'done') and done_at. Every row before this migration was written
after both legs, so each is 'done', done_at its created_at. New rows default to 'pending': a row that does not say it is
paid grants nothing. The downgrade removes the pending rows (purchases whose legs had not finished: the earlier route had
no record for them either, and a retry finishes them from the TEG's keys) and the two columns.

Revision ID: 0243_ctpl_purchase_status
Revises: 0242_conv_part_role_invited
"""
import sqlalchemy as sa
from alembic import op

revision = "0243_ctpl_purchase_status"
down_revision = "0242_conv_part_role_invited"
branch_labels = None
depends_on = None

STATUS_CHECK = "status IN ('pending', 'done')"


def upgrade() -> None:
    # every existing row was written after both legs had moved: 'done' (one metadata change on PostgreSQL 11+)
    op.add_column("contract_template_purchases",
                  sa.Column("status", sa.String(8), nullable=False, server_default="done"))
    op.add_column("contract_template_purchases", sa.Column("done_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE contract_template_purchases SET done_at = created_at WHERE done_at IS NULL")
    op.create_check_constraint("ck_ctpl_purchase_status", "contract_template_purchases", STATUS_CHECK)
    # a new row says what it is: the route writes 'pending' before the deposit and 'done' after the payout
    op.alter_column("contract_template_purchases", "status", server_default="pending")


def downgrade() -> None:
    op.execute("DELETE FROM contract_template_purchases WHERE status = 'pending'")
    op.drop_constraint("ck_ctpl_purchase_status", "contract_template_purchases", type_="check")
    op.drop_column("contract_template_purchases", "done_at")
    op.drop_column("contract_template_purchases", "status")
