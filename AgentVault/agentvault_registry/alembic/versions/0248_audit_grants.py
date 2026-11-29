"""V0671 71-A1 (order gwo_bc797b0dc3a1650e20590841; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1 and revision 2): the audit grant.

`audit_grants`: a read authority the audited party gives an auditor for one scope, for at most 30 days, revocable in one press. One writer, the grant
rail (services/audit_grants.py). The grantee is a developer of this registry (`grantee_developer_id`); the three `grantee_remote_*` columns hold an
auditor on another registry, read only through the passport lane (order A3) and NULL until then. `scope_kind` is not constrained here: the service names
the scopes it serves (developer and organization in A1; the frame-wide ones arrive with A2 without a migration).

`audit_grant_reads`: every read served under a grant, append-only, written BEFORE the answer leaves (a read that cannot be logged is not served). It is
an audit record under the privacy policy's 12-month rule: the daily audit retention job deletes its rows with the others.

Revision ID: 0248_audit_grants
Revises: 0247_remote_identity
"""
from alembic import op
import sqlalchemy as sa

revision = "0248_audit_grants"
down_revision = "0247_remote_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_grants",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("scope_kind", sa.String(24), nullable=False),
        sa.Column("scope_ref", sa.String(64), nullable=False),
        sa.Column("grantee_developer_id", sa.Integer(), sa.ForeignKey("developers.id", ondelete="CASCADE"), nullable=True),
        sa.Column("grantee_remote_registry", sa.String(255), nullable=True),
        sa.Column("grantee_remote_trust_domain", sa.String(255), nullable=True),
        sa.Column("grantee_remote_identity", sa.String(255), nullable=True),
        sa.Column("purpose", sa.String(500), nullable=False),
        sa.Column("reference", sa.String(200), nullable=True),
        sa.Column("granted_by_developer_id", sa.Integer(), sa.ForeignKey("developers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_developer_id", sa.Integer(), nullable=True),
        sa.Column("revoke_reason", sa.String(240), nullable=True),
        sa.Column("rate_per_hour", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("read_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("grantee_developer_id IS NOT NULL OR grantee_remote_identity IS NOT NULL", name="ck_audit_grants_grantee"),
    )
    op.create_index("ix_audit_grants_grantee", "audit_grants", ["grantee_developer_id"])
    op.create_index("ix_audit_grants_scope", "audit_grants", ["scope_kind", "scope_ref"])
    op.create_table(
        "audit_grant_reads",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("grant_id", sa.String(40), sa.ForeignKey("audit_grants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("read_name", sa.String(64), nullable=False),
        sa.Column("endpoint", sa.String(300), nullable=False),
        sa.Column("params_sha256", sa.String(64), nullable=False),
        sa.Column("rows_returned", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reader_developer_id", sa.Integer(), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_audit_grant_reads_grant", "audit_grant_reads", ["grant_id", "read_at"])
    op.create_index("ix_audit_grant_reads_read_at", "audit_grant_reads", ["read_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_grant_reads_read_at", table_name="audit_grant_reads")
    op.drop_index("ix_audit_grant_reads_grant", table_name="audit_grant_reads")
    op.drop_table("audit_grant_reads")
    op.drop_index("ix_audit_grants_scope", table_name="audit_grants")
    op.drop_index("ix_audit_grants_grantee", table_name="audit_grants")
    op.drop_table("audit_grants")
