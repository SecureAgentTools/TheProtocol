"""V0677 77-R5 (order gwo_3629d0590adc13edc799a18e; DESIGN_2026-11-25_INHOUSE_WORK.md, part R5): declared links and the owner reference.

  declared_links                 a developer's account, or an organization's firm, on another registry: its home as this registry's peer row
                                 names it, and the developer's number or the organization's id there. This home's press
                                 (here_confirmed_at), the other home's verified statement (there_confirmed_at) and the take-back
                                 (withdrawn_at, withdrawn_by here or there); live only while both homes confirmed it and nobody took it back.
                                 `owed` is the statement the other home has not taken yet (confirm or withdraw), sent again on the next press.
                                 One open row per (kind, owner here, home, account there): a partial unique index. A taken-back row stays.
  guild_bids.owner_ref_*         the owner a bid from another registry carried, as its home signed it and this registry verified it: the
                                 home (the peer row the presenter was bound to), the bidder's developer number there and, for a firm bid, the
                                 payee agent's. Never a name or an address.
  developers.owner_reference_consent_at   the developer's press: their agents' bids to other registries carry the owner reference.

Nothing is backfilled (no link and no owner reference existed before), nothing moves. services/declared_links.py reads and writes them.
The branch chains on 77-A1's 0263; session-code re-chains it at the V0677 cut.

Revision ID: 0285_declared_links
Revises: 0284_backlog_items
"""
from alembic import op
import sqlalchemy as sa

revision = "0285_declared_links"
down_revision = "0284_backlog_items"
branch_labels = None
depends_on = None

OWNER_CHECK = ("(kind = 'developer' AND developer_id IS NOT NULL AND organization_id IS NULL) OR "
               "(kind = 'organization' AND organization_id IS NOT NULL AND developer_id IS NULL)")
OPEN_INDEX = ("CREATE UNIQUE INDEX uq_declared_links_open ON declared_links "
              "(kind, COALESCE(CAST(developer_id AS TEXT), organization_id), lower(peer_home), peer_ref) WHERE withdrawn_at IS NULL")


def upgrade() -> None:
    op.create_table(
        "declared_links",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("developer_id", sa.Integer, sa.ForeignKey("developers.id", ondelete="CASCADE"), nullable=True),
        sa.Column("organization_id", sa.String, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True),
        sa.Column("peer_home", sa.String(255), nullable=False),
        sa.Column("peer_ref", sa.String(64), nullable=False),
        sa.Column("here_confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("there_confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_by", sa.String(8), nullable=True),
        sa.Column("owed", sa.String(16), nullable=True),
        sa.Column("owed_error", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(OWNER_CHECK, name="ck_declared_links_owner"),
        sa.CheckConstraint("withdrawn_by IS NULL OR withdrawn_by IN ('here', 'there')", name="ck_declared_links_withdrawn_by"),
        sa.CheckConstraint("owed IS NULL OR owed IN ('confirm', 'withdraw')", name="ck_declared_links_owed"),
    )
    op.create_index("ix_declared_links_developer", "declared_links", ["developer_id"])
    op.create_index("ix_declared_links_organization", "declared_links", ["organization_id"])
    op.execute(OPEN_INDEX)
    op.add_column("guild_bids", sa.Column("owner_ref_home", sa.String(255), nullable=True))
    op.add_column("guild_bids", sa.Column("owner_ref_developer", sa.String(20), nullable=True))
    op.add_column("guild_bids", sa.Column("owner_ref_payee_developer", sa.String(20), nullable=True))
    op.add_column("developers", sa.Column("owner_reference_consent_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("developers", "owner_reference_consent_at")
    op.drop_column("guild_bids", "owner_ref_payee_developer")
    op.drop_column("guild_bids", "owner_ref_developer")
    op.drop_column("guild_bids", "owner_ref_home")
    op.execute("DROP INDEX IF EXISTS uq_declared_links_open")
    op.drop_index("ix_declared_links_organization", table_name="declared_links")
    op.drop_index("ix_declared_links_developer", table_name="declared_links")
    op.drop_table("declared_links")
