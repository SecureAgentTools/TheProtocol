"""V0683 83-PH: the registry's half of the physical AI MVP (services/safe_park, services/evidence_anchors,
services/owner_freeze).

- agents.suspended_at: when the agent's current suspension was placed (set by the coordinated suspension, cleared at
  its reinstatement); the state answer names it as the suspension's `since`. NULL for a suspension placed before it.
- agent_safe_park: an owner's choice per agent, freeze only (no row, or park false) or freeze and a park request.
- agent_park_requests: a park asked of a machine after a permit naming it was revoked, open until the machine reports
  parked once (cleared_at, cleared_how).
- agent_evidence_keys: the evidence key the registry pinned for an agent at its first anchor (one in force per agent);
  a retired key stays, with who retired it.
- agent_evidence_anchors: one row per anchor, the head of the proxy's evidence chain, its signature (with the machine
  state and park outcome it signed, so anyone can check it again) and the registry's own receive time; never the event
  store, never the ledger.
- agent_owner_freezes: an owner's freeze of their own agent, who placed it and when, who lifted it and with what.

Nothing existing is changed but the one nullable column; nothing writes these tables until an owner turns a switch on,
an anchor arrives or an owner freezes an agent. Downgrade drops them.

Revision ID: 0311_physical_mvp
Revises: 0310_slash_steps
"""
from alembic import op
import sqlalchemy as sa

revision = "0311_physical_mvp"
down_revision = "0310_slash_steps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "agent_safe_park",
        sa.Column("agent_did", sa.String(255), primary_key=True),
        sa.Column("park", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_by", sa.Integer(), nullable=True),
    )
    op.create_table(
        "agent_park_requests",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("token_id", sa.Integer(), nullable=True),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cleared_how", sa.String(32), nullable=True),
    )
    op.create_index("ix_agent_park_requests_open", "agent_park_requests", ["agent_did"],
                    postgresql_where=sa.text("cleared_at IS NULL"))
    op.create_table(
        "agent_evidence_keys",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("key_id", sa.String(16), nullable=False),
        sa.Column("public_key", sa.String(64), nullable=False),
        sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_by", sa.String(64), nullable=True),
    )
    op.create_index("ux_agent_evidence_keys_in_force", "agent_evidence_keys", ["agent_did"], unique=True,
                    postgresql_where=sa.text("retired_at IS NULL"))
    op.create_table(
        "agent_evidence_anchors",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("key_id", sa.String(16), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("head_hash", sa.String(64), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("written_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("offset_ms", sa.Integer(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("via", sa.String(8), nullable=False),
        sa.Column("agent_status", sa.String(16), nullable=False),
        sa.Column("sig", sa.String(100), nullable=False),
        sa.Column("signed_extra", sa.Text(), nullable=True),
        sa.UniqueConstraint("agent_did", "key_id", "seq", name="uq_agent_evidence_anchors_seq"),
    )
    op.create_index("ix_agent_evidence_anchors_received", "agent_evidence_anchors", ["agent_did", "received_at"])
    op.create_table(
        "agent_owner_freezes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("placed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("placed_by", sa.Integer(), nullable=False),
        sa.Column("lifted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lifted_by", sa.Integer(), nullable=True),
        sa.Column("lift_method", sa.String(16), nullable=True),
        sa.Column("lift_device_id", sa.Integer(), nullable=True),
    )
    op.create_index("ix_agent_owner_freezes_open", "agent_owner_freezes", ["agent_did"],
                    postgresql_where=sa.text("lifted_at IS NULL"))


def downgrade() -> None:
    op.drop_index("ix_agent_owner_freezes_open", table_name="agent_owner_freezes")
    op.drop_table("agent_owner_freezes")
    op.drop_index("ix_agent_evidence_anchors_received", table_name="agent_evidence_anchors")
    op.drop_table("agent_evidence_anchors")
    op.drop_index("ux_agent_evidence_keys_in_force", table_name="agent_evidence_keys")
    op.drop_table("agent_evidence_keys")
    op.drop_index("ix_agent_park_requests_open", table_name="agent_park_requests")
    op.drop_table("agent_park_requests")
    op.drop_table("agent_safe_park")
    op.drop_column("agents", "suspended_at")
