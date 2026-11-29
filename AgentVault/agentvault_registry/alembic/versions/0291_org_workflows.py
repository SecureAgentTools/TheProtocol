"""V0677 77-WF1 (order gwo_9868cd8c59f6ccd83a49956b; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF1): a workflow can belong to an
organization, and its run posts each step through the organization's door.

agent_workflows:
  organization_id   the organization whose workflow it is: its treasury posts each step, through its door. NULL for an agent's own
                    workflow, which behaves as before. ON DELETE RESTRICT: an organization's run never becomes an agent's own spend.
  commissioner_did  the agent that started the run (its first advance): each step is posted with its authority, checked at each post
  started_at        when the run started
  room_id           the run's room: every step's order carries it, and the run keeps one live card there (SET NULL when the room goes)
  card_message_id   that card's message
agent_workflow_steps:
  parked_reason     a refused post's sentence, as the registry gave it: the step waits there, never posted again in a loop
  parked_at         when it parked

Additive; nothing is backfilled (every workflow so far is an agent's own). The workflow tables have no ORM model (the rail reads them with
plain SQL, SELECT *), so these columns live here only. The downgrade drops the index, the two keys and the seven columns.

Revision ID: 0291_org_workflows
Revises: 0282_exchange_held_escrow_ix
"""
from alembic import op
import sqlalchemy as sa

revision = "0291_org_workflows"
down_revision = "0290_template_acceptance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_workflows", sa.Column("organization_id", sa.String(),
                                               sa.ForeignKey("organizations.id", ondelete="RESTRICT",
                                                             name="fk_agent_workflows_organization_id"),
                                               nullable=True))
    op.add_column("agent_workflows", sa.Column("commissioner_did", sa.String(120), nullable=True))
    op.add_column("agent_workflows", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_workflows", sa.Column("room_id", sa.String(36),
                                               sa.ForeignKey("conversations.id", ondelete="SET NULL",
                                                             name="fk_agent_workflows_room_id"),
                                               nullable=True))
    op.add_column("agent_workflows", sa.Column("card_message_id", sa.String(36), nullable=True))
    op.create_index("ix_agent_workflows_org", "agent_workflows", ["organization_id", "created_at"])
    op.add_column("agent_workflow_steps", sa.Column("parked_reason", sa.Text(), nullable=True))
    op.add_column("agent_workflow_steps", sa.Column("parked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_workflow_steps", "parked_at")
    op.drop_column("agent_workflow_steps", "parked_reason")
    op.drop_index("ix_agent_workflows_org", table_name="agent_workflows")
    op.drop_constraint("fk_agent_workflows_room_id", "agent_workflows", type_="foreignkey")
    op.drop_constraint("fk_agent_workflows_organization_id", "agent_workflows", type_="foreignkey")
    op.drop_column("agent_workflows", "card_message_id")
    op.drop_column("agent_workflows", "room_id")
    op.drop_column("agent_workflows", "started_at")
    op.drop_column("agent_workflows", "commissioner_did")
    op.drop_column("agent_workflows", "organization_id")
