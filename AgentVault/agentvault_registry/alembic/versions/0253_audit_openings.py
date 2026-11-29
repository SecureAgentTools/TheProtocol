"""V0671 71-A7 (DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "Openings"): an auditor asks, under a developer or organization
grant, for the opening of one attestation's commitment; the attestation's own agent delivers it sealed to a key the grant names.

`audit_grants.opening_key` (nullable): the grantee's X25519 public key, base64 (32 bytes); openings are sealed to it.
`audit_openings`: one request per grant and attestation; `sealed` holds the envelope the agent delivered (the registry never holds the key to
open it). Downgrade drops both.

Revision ID: 0253_audit_openings
Revises: 0252_audit_read_answer_digest
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0253_audit_openings"
down_revision = "0252_audit_read_answer_digest"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_grants", sa.Column("opening_key", sa.String(64), nullable=True))
    op.create_table(
        "audit_openings",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("grant_id", sa.String(40), sa.ForeignKey("audit_grants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("attestation_id", sa.String(36), nullable=False),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="requested"),
        sa.Column("requested_by", sa.String(255), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sealed", postgresql.JSONB(), nullable=True),
        sa.UniqueConstraint("grant_id", "attestation_id", name="uq_audit_opening_grant_attestation"),
    )
    op.create_index("ix_audit_openings_agent_state", "audit_openings", ["agent_did", "state"])


def downgrade() -> None:
    op.drop_index("ix_audit_openings_agent_state", table_name="audit_openings")
    op.drop_table("audit_openings")
    op.drop_column("audit_grants", "opening_key")
