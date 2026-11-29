"""0282 — the held-escrow index (V0677 77-XS, order gwo_752c07e74f3c185e929af5ab).

Additive. A partial index over the orders that still hold escrow (escrow_amount is not matched_notional + escrow_refunded).
Measured on the sandbox (77-F8, read only, 2026-11-25): the exchange settlement worker's refund sweep
(services/exchange_service.refund_terminal_buys, every 2 seconds) read Sandbox Beta's whole order history, 587,412 orders, by a
parallel sequential scan and a sort, to find none (215 ms a call; 96.9 million rows read in ten quiet minutes), and the I-X3 escrow
sum (compute_invariants, every 60 seconds) read the same history. Held escrow is never negative there and sits on about 300 orders
of each frame (the resting buys, and the rejected ones the sum leaves out), so the index is small (40 kB on a copy of Beta's
data). It carries the three amounts, so the sum is an index-only scan: the planner cannot tell how few rows the predicate
keeps, and without them it kept the older escrow_live index (52 ms; 0.3 ms with them). Both queries name its predicate,
written the same way (exchange_service.HELD_ESCROW), so the planner may use it; a row whose escrow is all matched or refunded adds
exactly 0 to the sum and is never refunded, so both answer as before.

Plain CREATE INDEX (alembic runs in a transaction), IF NOT EXISTS: it builds inline at boot in one pass over the table (about a
second for 600,000 rows). The downgrade drops only this index.
"""
from alembic import op
from sqlalchemy import text

revision: str = "0282_exchange_held_escrow_ix"
down_revision: str = "0281_chat_session_invites"
branch_labels = None
depends_on = None

INDEX = "ix_exchange_orders_held_escrow"
CREATE_SQL = (
    f"CREATE INDEX IF NOT EXISTS {INDEX} ON exchange_orders (side, status, updated_at) "
    "INCLUDE (escrow_amount, matched_notional, escrow_refunded) "
    "WHERE escrow_amount <> (matched_notional + escrow_refunded)"
)


def upgrade() -> None:
    op.get_bind().execute(text(CREATE_SQL))


def downgrade() -> None:
    op.get_bind().execute(text(f"DROP INDEX IF EXISTS {INDEX}"))
