"""V0678 78-CF (after 77-A5 and 77-R2's finding 7; session-lead's ruling, work room 2796): a version 2 receipt and credential commit to an
order's related-party answer, never state it.

  guild_receipt_salts    (host side) one random 32-byte salt per order, made when its receipt is first issued; the commitment is sha256
                         over the canonical {party_relation, party_relation_because, salt}. Never read by any route.
  guild_travel_openings  (home side) the opening a host sent beside a travel credential, kept once it opened the signed commitment; the
                         home's fold, its replay and the record's split read the relation from it. No public read serves it.

Two new tables; nothing is written into existing rows.

Revision ID: 0300_relation_commitment
Revises: 0287_trust_fold_marks
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0300_relation_commitment"
down_revision = "0299_workflow_run_permit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_receipt_salts",
        sa.Column("order_id", sa.String(40), primary_key=True),
        sa.Column("salt", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_table(
        "guild_travel_openings",
        sa.Column("host_registry", sa.String(300), primary_key=True),
        sa.Column("order_id", sa.String(40), primary_key=True),
        sa.Column("opening", postgresql.JSONB(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("guild_travel_openings")
    op.drop_table("guild_receipt_salts")
