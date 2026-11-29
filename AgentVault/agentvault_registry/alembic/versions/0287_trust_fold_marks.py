"""V0677 77-R3 (order gwo_9721f09ddf363895fc13df9b; DESIGN_2026-11-25_INHOUSE_WORK.md, part R3): what a received travel credential fed into the
trust graph here. 0299 IS A PLACEHOLDER NUMBER: session-code renumbers it at the V0677 cut (sessionlogs2026/orders_v0677/MIGRATIONS_AND_LANES_V0677.md).

`guild_travel_credentials.trust_fold` (VARCHAR(8), NULL):
  NULL    received while every first delivery folded its trust edge (before TRUST_FOLD_MODE, or under off), so it is in the graph
  folded  its trust edge is in the graph here
  held    stored and shown, not scored (the host signed no unrelated relation into it: not stated)
The receive path writes it under TRUST_FOLD_MODE=on (routers/guild.receive_work_credential), and the replay of the past trust edges
(services/trust_replay.py) when it changes what a credential feeds. A Guild order needs no column: its own log carries the same fact (the verified
event's note, the replay's trust_unfolded and trust_refolded events). Nothing is backfilled (NULL already says what is true) and nothing moves.

The downgrade KEEPS the column (as 0118, which made the table, keeps its table): the marks must outlive a rollback of the code, or a later replay
would read an unfolded credential as folded and take its contribution out of its edge a second time. The old code never reads the column.

Revision ID: 0287_trust_fold_marks
Revises: 0286_agent_reachability
"""
from alembic import op

revision = "0287_trust_fold_marks"
down_revision = "0286_agent_reachability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE guild_travel_credentials ADD COLUMN IF NOT EXISTS trust_fold VARCHAR(8)")


def downgrade() -> None:
    pass
