"""Batch B, the cut: a room's invite is a role the database accepts.

V0659 (f) seats an invitee PENDING with role 'invited' (services/chat_rooms._invite), but ck_conv_part_role (0155, widened by
0214 for 'moderator') allows only 'owner', 'member' and 'moderator', so every invite failed on PostgreSQL with a check
violation. The act route refused `invite` with a 422 until Batch B's C3 opened it, so the failure was out of reach; on the
cut it is reached. The model carries no role check, so no test built from the model (SQLite or PostgreSQL) could see it.
This widens the check to 'invited'. The downgrade removes the pending invitations (the rows the narrower check refuses;
an accepted invite is already a member) and restores 0214's check.

Revision ID: 0242_conv_part_role_invited
Revises: 0241_org_door_audit_events
"""
from alembic import op

revision = "0242_conv_part_role_invited"
down_revision = "0241_org_door_audit_events"
branch_labels = None
depends_on = None

# the roles a participant row may hold; tests/test_room_invite_role_check.py holds the chat code's writes to it
ROLES = ("owner", "member", "moderator", "invited")
ROLE_CHECK = "role IN (" + ",".join(f"'{r}'" for r in ROLES) + ")"
PREVIOUS_ROLE_CHECK = "role IN ('owner','member','moderator')"     # 0214's


def upgrade() -> None:
    op.drop_constraint("ck_conv_part_role", "conversation_participants", type_="check")
    op.create_check_constraint("ck_conv_part_role", "conversation_participants", ROLE_CHECK)


def downgrade() -> None:
    op.execute("DELETE FROM conversation_participants WHERE role = 'invited' AND state = 'pending'")
    op.execute("UPDATE conversation_participants SET role = 'member' WHERE role = 'invited'")
    op.drop_constraint("ck_conv_part_role", "conversation_participants", type_="check")
    op.create_check_constraint("ck_conv_part_role", "conversation_participants", PREVIOUS_ROLE_CHECK)
