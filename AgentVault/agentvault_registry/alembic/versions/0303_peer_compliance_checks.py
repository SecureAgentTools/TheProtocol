"""V0679 79-CDS: an operator's compliance checks summary, kept on its frame's federated_registry_compliance row.

N1 (approved 2026-11-28): an operator answers its parent frame's policy-compliance poll with its checks' summary (counts only, audit
grants without counts); the frame keeps it from the same fetch: `peer_checks` (JSONB, the sanitized summary) and `peer_checks_at` (when
the frame read it). Both nullable: a peer that sends none (the other frame's operators, an operator before this release) keeps NULL.

Revision ID: 0303_peer_compliance_checks
Revises: 0302_compliance_check_readings
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0303_peer_compliance_checks"
down_revision = "0302_compliance_check_readings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("federated_registry_compliance", sa.Column("peer_checks", postgresql.JSONB(), nullable=True))
    op.add_column("federated_registry_compliance", sa.Column("peer_checks_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("federated_registry_compliance", "peer_checks_at")
    op.drop_column("federated_registry_compliance", "peer_checks")
