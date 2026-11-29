"""V0674 74-RA (order gwo_1249377068bfa0267db35e26): a chat approval asked by a developer.

A member's own treasury draw above the organization's approval threshold asks, as the member, in the organization's room (services/pack_rules
._hold_member_draw): requester_developer_id beside requester_agent_did, exactly one of them (ck_chat_approval_one_requester); the member's
client_ref is unique per member as an agent's is per agent; consumed_by_developer_id records the member's one use. An agent's approval is unchanged.

Downgrade: requester_agent_did is NOT NULL again, so the approvals members asked are DELETED first (take a copy before a rollback).

Revision ID: 0258_chat_approval_developer
Revises: 0257_room_files_on_copies
"""
from alembic import op
import sqlalchemy as sa

revision = "0258_chat_approval_developer"
down_revision = "0257_room_files_on_copies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("chat_approvals", "requester_agent_did", existing_type=sa.String(255), nullable=True)
    op.add_column("chat_approvals", sa.Column("requester_developer_id", sa.Integer(), nullable=True))
    op.add_column("chat_approvals", sa.Column("consumed_by_developer_id", sa.Integer(), nullable=True))
    op.create_unique_constraint("uq_chat_approval_dev_client_ref", "chat_approvals", ["requester_developer_id", "client_ref"])
    op.create_check_constraint("ck_chat_approval_one_requester", "chat_approvals",
                               "(requester_agent_did IS NULL) <> (requester_developer_id IS NULL)")


def downgrade() -> None:
    op.drop_constraint("ck_chat_approval_one_requester", "chat_approvals", type_="check")
    op.drop_constraint("uq_chat_approval_dev_client_ref", "chat_approvals", type_="unique")
    op.execute("DELETE FROM chat_approvals WHERE requester_agent_did IS NULL")
    op.drop_column("chat_approvals", "consumed_by_developer_id")
    op.drop_column("chat_approvals", "requester_developer_id")
    op.alter_column("chat_approvals", "requester_agent_did", existing_type=sa.String(255), nullable=False)
