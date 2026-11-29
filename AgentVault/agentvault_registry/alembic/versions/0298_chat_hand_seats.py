"""V0677 77-H3 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H3): a hand's seat in its organization's room.

A hand (an agent of an organization agent's developer, holding a permit for the organization's door, 77-H1) is seated in the
organization's room by presenting that permit. Its participant row names its parent (the permit's issuer), the permit it sits on, and
when the seat ended (its permit revoked or expired, or its issuer's authority gone). services/chat_hands.py holds the rules.

Revision ID: 0298_chat_hand_seats
Revises: 0283_org_door_permit_uses
"""
from alembic import op
import sqlalchemy as sa

revision = "0298_chat_hand_seats"
down_revision = "0297_registry_key_archive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversation_participants", sa.Column("hand_of_did", sa.String(255), nullable=True))
    op.add_column("conversation_participants", sa.Column("hand_permit_id", sa.BigInteger(), nullable=True))
    op.add_column("conversation_participants", sa.Column("hand_ended_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_conversation_participants_hand_permit", "conversation_participants", ["hand_permit_id"],
                    postgresql_where=sa.text("hand_permit_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("ix_conversation_participants_hand_permit", table_name="conversation_participants")
    op.drop_column("conversation_participants", "hand_ended_at")
    op.drop_column("conversation_participants", "hand_permit_id")
    op.drop_column("conversation_participants", "hand_of_did")
