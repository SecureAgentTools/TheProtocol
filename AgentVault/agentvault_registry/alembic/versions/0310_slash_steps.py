"""V0683 83-FF: each step of a slash is made once (services/slash_order), and a hold the TEG no longer has is said.

- slash_steps: one row per step a slash made, under the step's key (the same key its moves carry at the TEG): the bond's
  forfeit, the release of the locks with its penalty, the move of liquid units, for the slashed agent and for each agent
  of a cascade. A decision that runs the slash again (a second approval, a retry after a refusal, a decision that stopped
  half way) reads the row and makes the step no second time: a bond is forfeited once per slash, a lock slash releases
  its locks once. `done` is false while a released step's moves to the treasury are not all confirmed: the next decision
  asks the TEG for them again under the same keys and makes nothing else.
- agent_funds_holds.teg_gone_at: when the worker found that the TEG no longer has a hold this registry still records
  (the hold's payouts keep waiting until a person ends it); teg_gone_told_at: when the administrators and the placer were
  told.

Nothing existing is changed; nothing writes these columns or the table until a slash runs or the worker finds a hold gone.
Downgrade drops them.

Revision ID: 0310_slash_steps
Revises: 0309_mcp_learned_toolsets
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0310_slash_steps"
down_revision = "0309_mcp_learned_toolsets"
branch_labels = None
depends_on = None

STEPS = "slash_steps"
HOLDS = "agent_funds_holds"


def upgrade() -> None:
    op.create_table(
        STEPS,
        sa.Column("key", sa.String(255), primary_key=True),
        sa.Column("slash_ref", sa.String(300), nullable=False),
        sa.Column("agent_did", sa.String(255), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("amount", sa.Numeric(36, 18), nullable=False, server_default=sa.text("0")),
        sa.Column("planned", sa.Numeric(36, 18), nullable=True),
        sa.Column("unlocked", sa.Numeric(36, 18), nullable=False, server_default=sa.text("0")),
        sa.Column("penalty", sa.Numeric(36, 18), nullable=False, server_default=sa.text("0")),
        sa.Column("penalty_moved", sa.Numeric(36, 18), nullable=False, server_default=sa.text("0")),
        sa.Column("done", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("tx_id", sa.String(255), nullable=True),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("source IN ('bond', 'stake', 'liquid')", name="ck_slash_steps_source"),
    )
    op.create_index("ix_slash_steps_slash_ref", STEPS, ["slash_ref"])
    op.add_column(HOLDS, sa.Column("teg_gone_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(HOLDS, sa.Column("teg_gone_told_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column(HOLDS, "teg_gone_told_at")
    op.drop_column(HOLDS, "teg_gone_at")
    op.drop_index("ix_slash_steps_slash_ref", table_name=STEPS)
    op.drop_table(STEPS)
