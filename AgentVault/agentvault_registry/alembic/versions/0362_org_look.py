"""V0691 91-OL: an organization's own look, shown after its members voted for it (sessionlogs2026/orders_v0691/DESIGN_91OL.md, decision 1).

content_change_logos: the picture of a look change, kept with the change. 'proposed' is the picture read once at the proposal (from its logo_url
through the outbound guard, or sent with it as logo_file), so the members vote on the picture that is shown later and nobody can exchange it
after the vote; 'before' is the logo the apply replaced, so the undo puts it back byte for byte. One row per change and part; a change that is
deleted takes its pictures with it.

Adds only: an earlier image never reads the table. The downgrade drops it: a downgrade below 0236 drops content_changes, which this table refers
to, and an image before this one never reads the pictures (the hosted logo itself stays in organization_logos).

91-OL2: content_changes.code_distribution_id may be empty, for the two look kinds only (CHECK ck_content_changes_line_or_look): an organization
without a release line decides its own look. The downgrade drops the CHECK and leaves the column open: an earlier image writes a line on every
change, and the rows without one stay (an earlier image answers 404 for them; this image reads them again).

91-OL3: content_changes.taken_back, what the registry took back of a look change, part by part (logo, tagline, colour, text), with the keys that are
refused for the organization afterwards. Adds only; an earlier image never reads it, and the downgrade drops it.

Revision ID: 0362_org_look
Revises: 0360_a2a_collect
"""
from alembic import op

revision = "0362_org_look"
down_revision = "0360_a2a_collect"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS content_change_logos ("
        " change_id VARCHAR(40) NOT NULL REFERENCES content_changes(id) ON DELETE CASCADE,"
        " part VARCHAR(8) NOT NULL CONSTRAINT ck_content_change_logos_part CHECK (part IN ('proposed', 'before')),"
        " content_type VARCHAR(32) NOT NULL,"
        " data BYTEA NOT NULL,"
        " sha256 VARCHAR(64) NOT NULL,"
        " size INTEGER NOT NULL,"
        " created_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
        " PRIMARY KEY (change_id, part))")
    op.execute("ALTER TABLE content_changes ADD COLUMN IF NOT EXISTS taken_back JSONB")
    op.execute("ALTER TABLE content_changes ALTER COLUMN code_distribution_id DROP NOT NULL")
    op.execute("ALTER TABLE content_changes DROP CONSTRAINT IF EXISTS ck_content_changes_line_or_look")
    op.execute("ALTER TABLE content_changes ADD CONSTRAINT ck_content_changes_line_or_look"
               " CHECK (code_distribution_id IS NOT NULL OR kind IN ('branding', 'console_text'))")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS content_change_logos")
    op.execute("ALTER TABLE content_changes DROP COLUMN IF EXISTS taken_back")
    op.execute("ALTER TABLE content_changes DROP CONSTRAINT IF EXISTS ck_content_changes_line_or_look")
