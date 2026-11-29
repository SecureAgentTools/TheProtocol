"""V0671 71-RG2 (DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.2, revision 2 points 2 to 5 and 10): regulatory certificates.

`issued_certificates` (a regulator frame): each certificate this registry signed, its facts, the approval its official decided (with presence) and
consumed for it, its delivery to the certified frame, its withdrawal. One writer: services/regulatory_certificates.py.
`held_certificates` (a certified frame): each certificate a regulator delivered, verified against the regulator's licence (its key and its role
claim), and the regulator's key for its withdrawal list. One writer: the same module. The card publishes the live ones.

Revision ID: 0251_regulatory_certificates
Revises: 0250_audit_read_remote
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0251_regulatory_certificates"
down_revision = "0250_audit_read_remote"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "issued_certificates",
        sa.Column("hash", sa.String(64), primary_key=True),
        sa.Column("subject_trust_domain", sa.String(255), nullable=False),
        sa.Column("subject_name", sa.String(255), nullable=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("jws", sa.Text(), nullable=False),
        sa.Column("approval_id", sa.String(44), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivery_error", sa.String(240), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_reason", sa.String(240), nullable=True),
    )
    op.create_index("ix_issued_certificates_subject", "issued_certificates", ["subject_trust_domain"])
    op.create_table(
        "held_certificates",
        sa.Column("hash", sa.String(64), primary_key=True),
        sa.Column("issuer_trust_domain", sa.String(255), nullable=False),
        sa.Column("issuer_name", sa.String(255), nullable=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("jws", sa.Text(), nullable=False),
        sa.Column("issuer_key", postgresql.JSONB(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_reason", sa.String(240), nullable=True),
    )
    op.create_index("ix_held_certificates_issuer", "held_certificates", ["issuer_trust_domain"])


def downgrade() -> None:
    op.drop_index("ix_held_certificates_issuer", table_name="held_certificates")
    op.drop_table("held_certificates")
    op.drop_index("ix_issued_certificates_subject", table_name="issued_certificates")
    op.drop_table("issued_certificates")
