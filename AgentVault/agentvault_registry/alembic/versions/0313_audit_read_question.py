"""V0683 83-GR: an audit grant's read log keeps the question each read asked, and a grant keeps the read list it was opened with.

  * audit_grant_reads.question (JSONB, null): the read's checked question (services/audit_ledger.validate: a window, filters, ids inside the
    grant's scope), kept beside its fingerprint so the audited party sees what was asked; null for a read that takes none, and for every row
    written before this revision. It is deleted with its row (the 12-month retention of the read log).
  * audit_grants.reads_version (integer, not null, 1): which list of reads a grant serves. Every grant that exists is 1, the list its owner
    saw when opening it; a grant opened from this release on is 2, which adds the ledger reads.

Downgrade drops both columns (the questions logged go with them; the fingerprints stay).

Revision ID: 0313_audit_read_question
Revises: 0312_swarm_findings
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0313_audit_read_question"
down_revision = "0312_swarm_findings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_grant_reads", sa.Column("question", postgresql.JSONB(), nullable=True))
    op.add_column("audit_grants", sa.Column("reads_version", sa.Integer(), nullable=False, server_default="1"))


def downgrade() -> None:
    op.drop_column("audit_grants", "reads_version")
    op.drop_column("audit_grant_reads", "question")
