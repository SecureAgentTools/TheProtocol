"""V0674 74-X25 (DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md section 3.7, coherence rule 3): the served-log of the card feed.

`org_card_exports`: one append-only row for each (card, peer, card version, outcome) the card feed puts on the wire, written ONLY for the native cards of an organization whose
data_residency rule is ENFORCED (a shadow pack, no pack and the frame's off write nothing, so the table stays small). The feed is pull-based and kept no record of what it served,
so "no card of an organization is exported to a peer outside its regions" could not be verified; the verifier's pack_exports_coherent reads this table.

A row names the organization, the card (its id, its agent's DID and its version: the card's updated_at at the time), the peer (the SPIFFE id that presented, the name of its
registry row and its trust domain), the outcome (`served`: the card left in full; `tombstone`: it left as the content-free unlisted tombstone), the pack that governed and the
region the residency decision used (null: the peer declared none, or the feed could not place it), the ENFORCED packs' regions at that moment (so a later edit of the pack never
turns an old, lawful row into a breach), and when. ONE writer (services/pack_rules.record_served); nothing updates a row; the audit-retention sweep deletes them (the frame's cap, and the
organization's own window like org_compliance_events). Downgrade drops it.

Revision ID: 0256_org_card_exports
Revises: 0255_org_compliance_reports
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0256_org_card_exports"
down_revision = "0255_org_compliance_reports"
branch_labels = None
depends_on = None

OUTCOMES = ("served", "tombstone")


def upgrade() -> None:
    op.create_table(
        "org_card_exports",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.String(255), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("card_id", sa.String(64), nullable=False),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("card_version", sa.String(40), nullable=False),
        sa.Column("peer", sa.String(255), nullable=False),
        sa.Column("peer_name", sa.String(255), nullable=True),
        sa.Column("peer_trust_domain", sa.String(255), nullable=True),
        sa.Column("outcome", sa.String(12), nullable=False),
        sa.Column("pack", sa.String(40), nullable=False),
        sa.Column("region", sa.String(32), nullable=True),
        sa.Column("rules", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("outcome IN ('" + "', '".join(OUTCOMES) + "')", name="ck_org_card_exports_outcome"),
        sa.UniqueConstraint("org_id", "card_id", "peer", "card_version", "outcome", name="uq_org_card_exports_card_peer_version"),
    )
    op.create_index("ix_org_card_exports_org_at", "org_card_exports", ["org_id", "at"])


def downgrade() -> None:
    op.drop_index("ix_org_card_exports_org_at", table_name="org_card_exports")
    op.drop_table("org_card_exports")
