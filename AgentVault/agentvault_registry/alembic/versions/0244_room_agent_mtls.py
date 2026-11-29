"""Batch B P4 (order C4, gwo_5b4e5e6b): a room's owner can require an active mTLS identity of every agent in it.

`conversations.agent_mtls_required`: when true, an AGENT seat reads, posts and receives in the room only while its registry
holds it enrolled in IRONHAND and not revoked (agents.mtls_enabled, agents.mtls_revoked_at); people are not affected. One
writer: the owner's `mtls` act on the host; a mirror copies it from the host's head. False by default, so every room is
as before.
`conversation_participants.parked_role`: set while the rule holds a remote agent's seat for its home's word (the seat goes
pending with role 'invited'): the role it had, which its home's next join, or the owner turning the rule off, gives back.
NULL on every existing seat. Downgrade first gives every seat still held back its role (what the owner's off act does: a
held seat dropped with its role would read as a pending invitation, and 0242's downgrade deletes those), then drops both
columns.

Revision ID: 0244_room_agent_mtls
Revises: 0243_ctpl_purchase_status
"""
from alembic import op
import sqlalchemy as sa

revision = "0244_room_agent_mtls"
down_revision = "0243_ctpl_purchase_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("agent_mtls_required", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("conversation_participants", sa.Column("parked_role", sa.String(12), nullable=True))


def downgrade() -> None:
    op.execute("UPDATE conversation_participants SET state = 'active', role = parked_role "
               "WHERE parked_role IS NOT NULL AND state = 'pending' AND role = 'invited'")
    op.drop_column("conversation_participants", "parked_role")
    op.drop_column("conversations", "agent_mtls_required")
