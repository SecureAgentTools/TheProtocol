"""V0682 82-S3 (F8): the forensic scanner's Open Findings inbox gets its migration.

forensic_findings was created by the scanner itself (background_tasks/forensic_scanner.py), with CREATE TABLE IF NOT
EXISTS at the start of every cycle, so it existed only on a registry where the scanner had run, and nothing recorded its
shape. It is created here, with the columns the scanner wrote, and the scanner no longer creates it.

Where the scanner already ran, the table is there with its findings: IF NOT EXISTS keeps it, rows and all. The downgrade
leaves it too, for the same reason: on such a registry it held findings before this migration, and the code before 0306
creates it itself when it is missing and reads the same columns.

Revision ID: 0306_forensic_findings
Revises: 0305_peer_autoslash_daily_cap
"""
from alembic import op
from sqlalchemy import text

revision = "0306_forensic_findings"
down_revision = "0305_peer_autoslash_daily_cap"
branch_labels = None
depends_on = None

FORENSIC_FINDINGS = """
CREATE TABLE IF NOT EXISTS forensic_findings (
  finding_key  text PRIMARY KEY,
  source       text NOT NULL,
  severity     text NOT NULL,
  title        text NOT NULL,
  detail       text,
  count        bigint,
  amount       numeric(36,18),
  currency     text,
  frame        text,
  status       text NOT NULL DEFAULT 'open',
  first_seen   timestamptz NOT NULL DEFAULT now(),
  last_seen    timestamptz NOT NULL DEFAULT now(),
  acked_at     timestamptz,
  acked_by     text
)
"""


def upgrade() -> None:
    op.get_bind().execute(text(FORENSIC_FINDINGS))


def downgrade() -> None:
    # The table stays (see the module docstring): it may hold findings written before this migration existed.
    pass
