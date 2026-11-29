"""V0677 77-B1 (order gwo_4dc3de3b1963d721b364bffb; sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4, part B1): the backlog's items and
their raised hands.

  backlog_items   one item of the protocol's backlog or of one organization's (and, where it has several, one of its release lines): the
                  title, the problem, what proves it done (in words; optionally a test of design 1 or a work type's template version), the
                  paths it would touch, its kind and size, a suggested bounty as a plain number (no unit: nothing is locked until the item
                  is scheduled, part B2), its state (proposed, accepted, scheduled, in_work, done, or dropped with a reason), the
                  security-sensitive mark, who proposed it and who decided, and its links: its order once scheduled and its code change
                  once proposed (written by part B2), and the release that carried it. Who proposed and who decided are developer ids, or
                  a passport contributor's negative key (services/code_passport.contributor_key), plain integers with no foreign key, as
                  the code change rail's developer columns are. An item is never a Guild order and no board reads this table.
  backlog_hands   "I would take this": one per person per item (the primary key), no weight, no vote.
The checks hold the rules the rail keeps (services/backlog.py): a drop says why, and only a drop has a reason; the release that carried an
item is a release name on a done item, with its time; an organization's item names its organization and only it may name a line.

Revision ID: 0284_backlog_items
Revises: 0283_org_door_permit_uses
(0264 is 77-P1's, on another branch; the chain is set at the cut.)
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0284_backlog_items"
down_revision = "0283_org_door_permit_uses"
branch_labels = None
depends_on = None

ITEM_CHECKS = {
    "ck_backlog_items_id": "id ~ '^bli_[0-9a-f]{24}$'",
    "ck_backlog_items_scope": "scope IN ('protocol', 'organization')",
    "ck_backlog_items_scope_org": "(scope = 'protocol') = (organization_id IS NULL)",
    "ck_backlog_items_line_org": "code_distribution_id IS NULL OR scope = 'organization'",
    "ck_backlog_items_state": "state IN ('proposed', 'accepted', 'scheduled', 'in_work', 'done', 'dropped')",
    "ck_backlog_items_kind": "kind IN ('code', 'test', 'docs', 'design', 'ops', 'research')",
    "ck_backlog_items_size": "size IN ('S', 'M', 'L')",
    "ck_backlog_items_bounty": "suggested_bounty IS NULL OR suggested_bounty > 0",
    "ck_backlog_items_paths": "jsonb_typeof(paths) = 'array'",
    "ck_backlog_items_dropped_says_why": "(state = 'dropped') = (drop_reason IS NOT NULL)",
    "ck_backlog_items_release": "released_in IS NULL OR released_in ~ '^V[0-9]{4}(_[a-z][a-z0-9-]{1,39})?$'",
    "ck_backlog_items_shipped_at": "(released_in IS NULL) = (shipped_at IS NULL)",
    "ck_backlog_items_shipped_done": "released_in IS NULL OR state = 'done'",
}


def upgrade() -> None:
    op.create_table(
        "backlog_items",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("organization_id", sa.String(),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT", name="fk_backlog_items_organization_id"), nullable=True),
        sa.Column("code_distribution_id", sa.String(40),
                  sa.ForeignKey("code_distributions.id", ondelete="RESTRICT", name="fk_backlog_items_code_distribution_id"), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("problem", sa.Text(), nullable=False),
        sa.Column("proof", sa.Text(), nullable=False),
        sa.Column("proof_test", postgresql.JSONB(), nullable=True),
        sa.Column("paths", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("size", sa.String(2), nullable=False),
        sa.Column("suggested_bounty", sa.Numeric(24, 6), nullable=True),
        sa.Column("security_sensitive", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("state", sa.String(16), nullable=False, server_default="proposed"),
        sa.Column("drop_reason", sa.String(500), nullable=True),
        sa.Column("proposer_key", sa.Integer(), nullable=False),
        sa.Column("accepted_by", sa.Integer(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dropped_by", sa.Integer(), nullable=True),
        sa.Column("dropped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("order_id", sa.String(64), nullable=True),
        sa.Column("code_change_id", sa.String(40), nullable=True),
        sa.Column("released_in", sa.String(64), nullable=True),
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("shipped_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        *[sa.CheckConstraint(expr, name=name) for name, expr in ITEM_CHECKS.items()],
    )
    op.create_index("ix_backlog_items_scope_state", "backlog_items", ["scope", "state"])
    op.create_index("ix_backlog_items_organization_id", "backlog_items", ["organization_id"])
    op.create_table(
        "backlog_hands",
        sa.Column("item_id", sa.String(40), sa.ForeignKey("backlog_items.id", ondelete="CASCADE", name="fk_backlog_hands_item_id"),
                  primary_key=True),
        sa.Column("person_key", sa.Integer(), primary_key=True),
        sa.Column("raised_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("backlog_hands")
    op.drop_index("ix_backlog_items_organization_id", table_name="backlog_items")
    op.drop_index("ix_backlog_items_scope_state", table_name="backlog_items")
    op.drop_table("backlog_items")
