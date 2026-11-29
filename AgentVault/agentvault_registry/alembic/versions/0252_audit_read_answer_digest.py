"""V0671 71-A6 (DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "the evidence bundle"): each read under an audit grant records
the digest of the exact answer it served, so the grant's signed evidence manifest can prove the answers an auditor holds.

`audit_grant_reads.answer_sha256` (nullable): sha256 of the answer's canonical JSON (sorted keys, tight separators), as the reader received it.
NULL for a read served before this migration. Downgrade drops it.

Revision ID: 0252_audit_read_answer_digest
Revises: 0251_regulatory_certificates
"""
from alembic import op
import sqlalchemy as sa

revision = "0252_audit_read_answer_digest"
down_revision = "0251_regulatory_certificates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_grant_reads", sa.Column("answer_sha256", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("audit_grant_reads", "answer_sha256")
