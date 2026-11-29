"""V0671 71-A3 (DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "a remote auditor"): a read relayed from an auditor's home registry
over the code passport lane (purpose audit_read) is logged with who read it.

`audit_grant_reads.reader_remote` (nullable): the remote reader, `<their id at home>@<their home registry>`, as the home's signed card names them;
NULL for a reader of this registry (reader_developer_id). Downgrade drops it.

Revision ID: 0250_audit_read_remote
Revises: 0249_audit_grant_presence
"""
from alembic import op
import sqlalchemy as sa

revision = "0250_audit_read_remote"
down_revision = "0249_audit_grant_presence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_grant_reads", sa.Column("reader_remote", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("audit_grant_reads", "reader_remote")
