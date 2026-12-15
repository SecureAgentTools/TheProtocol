"""V0685 85-B2: a held swap into a frame of a partner root carries its cross-root stamp.

fx_route_dead_letters gains one nullable column:
- cross_root: the stamp {home_root, host_root, treaty, governing_policy} of a swap into a frame of a partner root,
  written by the swap's three park sites (routers/teg_integration._fx_cross_currency_swap) and absent on every other
  row. services/fx_held_close.py decides by it whether the held swap's destination is a frame of a partner root, never
  by the peer rows as they read at the close (a row renamed or deleted since cannot change it).

Adds only; writes nothing into existing rows. The downgrade keeps the column on purpose (as 0316's does): an older
image ignores it, and it is the only record that a held swap's credit runs on a frame of a partner root, so a rollback
and a later upgrade keep it.

Revision ID: 0317_fx_dead_letter_cross_root
Revises: 0316_federation_partner_roots
"""
from alembic import op

revision = "0317_fx_dead_letter_cross_root"
down_revision = "0316_federation_partner_roots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE fx_route_dead_letters ADD COLUMN IF NOT EXISTS cross_root JSONB NULL;")


def downgrade() -> None:
    """Keeps the column on purpose (see the module docstring)."""
