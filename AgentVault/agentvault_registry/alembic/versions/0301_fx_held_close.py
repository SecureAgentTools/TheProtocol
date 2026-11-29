"""V0679 78-HS: a held swap dead letter is closed by an admin act on the ledger's own evidence.

fx_route_dead_letters gains seven nullable columns:
- swap_stage, dest_teg_id, dest_registry_id: where a held swap (phase swap_unknown) stopped (lock, credit or refund) and where its
  credit runs, written by the swap's three park sites (routers/teg_integration._fx_cross_currency_swap). A row parked before this
  revision carries neither; services/fx_held_close.py places it from its note's fixed wording, or refuses it.
- close_evidence, closed_by, closed_reason, closed_at: the close (POST /api/v1/teg/fx/dead-letters/{id}/close-held): what each source
  answered for each leg, who asked and why.

Nothing is written into existing rows.

Revision ID: 0301_fx_held_close
Revises: 0300_relation_commitment
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0301_fx_held_close"
down_revision = "0300_relation_commitment"
branch_labels = None
depends_on = None

COLUMNS = (
    ("swap_stage", sa.String(16)),
    ("dest_teg_id", sa.String(120)),
    ("dest_registry_id", sa.String(120)),
    ("close_evidence", postgresql.JSONB()),
    ("closed_by", sa.String(120)),
    ("closed_reason", sa.String(300)),
    ("closed_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for name, kind in COLUMNS:
        op.add_column("fx_route_dead_letters", sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    for name, _kind in reversed(COLUMNS):
        op.drop_column("fx_route_dead_letters", name)
