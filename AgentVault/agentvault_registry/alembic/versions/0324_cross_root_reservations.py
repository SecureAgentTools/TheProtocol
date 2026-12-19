"""V0686 86-TX: what this frame has promised to pay into a frame of a partner root, and the room kept for it there.

- cross_root_reservations: one row per payout this frame promised (services/cross_root_reservations): the act and what it pays (`reference`),
  the partner root's frame, the payee, the wallet that pays, the amount in this frame's unit and the most it may move in theirs, the treaty's
  stamp taken when the promise was made, the swap that pays it and its first leg's ledger transaction, and its state: `asked` (written before
  the receiving ledger is asked), `open` (in the act's own commit) or `ended` (with what ended it). At most one asked or open row per act and
  reference.
- cross_root_ledgers: the last answer of each such frame's ledger: its numbers for this frame, how the treaty stands on that side and until
  when, and when it was last asked without an answer.
- a2a_payment_authorizations gains currency, payee_home_root, cross_root, fx_route_id and fx_transaction_id: set on a payment to a payee homed
  on a frame of a partner root, NULL on every other one and on every row written before.
- event_emission_policies: A2APaymentSettled (the receipt of such a payment) is emitted by the registry and skipped in the projection: the
  swap under it already carries the money.

Adds only; writes nothing into existing rows. The downgrade drops the two tables and keeps the columns and the policy row on purpose (as 0323's
does): an older image ignores them, and the columns are the only record under which treaty a payment was settled.

Revision ID: 0324_cross_root_reservations
Revises: 0323_audit_grant_cross_root
"""
from alembic import op
from sqlalchemy import text

revision = "0324_cross_root_reservations"
down_revision = "0323_audit_grant_cross_root"
branch_labels = None
depends_on = None

# event_type: (emit_from_registry, emit_from_teg, skip_in_projection); a literal, because tests/test_emission_policy_catalog.py reads it from the AST
EMISSION_POLICY_ROWS = {
    "A2APaymentSettled": (True, False, True),
}


def upgrade() -> None:
    # the event's row first, before anything emits the type (an operator's own seed may have written it already)
    bind = op.get_bind()
    for evt, (reg, teg, skip) in EMISSION_POLICY_ROWS.items():
        bind.execute(text("""
            INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection)
            VALUES (:evt, :teg, :reg, :skip)
            ON CONFLICT (event_type) DO NOTHING
        """), {"evt": evt, "reg": reg, "teg": teg, "skip": skip})
    op.execute("""
        CREATE TABLE IF NOT EXISTS cross_root_reservations (
            id VARCHAR(64) PRIMARY KEY,
            act VARCHAR(32) NOT NULL,
            reference VARCHAR(128) NOT NULL,
            partner_root VARCHAR(255) NOT NULL,
            partner_frame VARCHAR(255) NOT NULL,
            payee_did VARCHAR(300) NOT NULL,
            wallet_did VARCHAR(300) NOT NULL,
            amount NUMERIC(30, 6) NOT NULL,
            currency VARCHAR(16) NOT NULL,
            reserved_amount NUMERIC(36, 18) NOT NULL,
            reserved_currency VARCHAR(16) NOT NULL,
            cross_root JSONB NOT NULL,
            state VARCHAR(12) NOT NULL DEFAULT 'asked',
            reason VARCHAR(400) NULL,
            last_refusal VARCHAR(500) NULL,
            swap_id VARCHAR(64) NULL,
            swap_at TIMESTAMPTZ NULL,
            transaction_id VARCHAR(128) NULL,
            treaty_until TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            opened_at TIMESTAMPTZ NULL,
            ended_at TIMESTAMPTZ NULL,
            told_at TIMESTAMPTZ NULL,
            CONSTRAINT ck_cross_root_reservations_state CHECK (state IN ('asked', 'open', 'ended')),
            CONSTRAINT ck_cross_root_reservations_amounts CHECK (amount > 0 AND reserved_amount > 0)
        );
    """)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_cross_root_reservations_live ON cross_root_reservations (act, reference) "
               "WHERE state <> 'ended';")
    op.execute("CREATE INDEX IF NOT EXISTS ix_cross_root_reservations_frame ON cross_root_reservations (partner_frame, state);")
    op.execute("CREATE INDEX IF NOT EXISTS ix_cross_root_reservations_wallet ON cross_root_reservations (wallet_did) "
               "WHERE state <> 'ended';")
    op.execute("CREATE INDEX IF NOT EXISTS ix_cross_root_reservations_reference ON cross_root_reservations (act, reference, created_at);")
    op.execute("CREATE INDEX IF NOT EXISTS ix_cross_root_reservations_swap ON cross_root_reservations (swap_id) "
               "WHERE swap_id IS NOT NULL;")
    op.execute("""
        CREATE TABLE IF NOT EXISTS cross_root_ledgers (
            trust_domain VARCHAR(255) PRIMARY KEY,
            said_at TIMESTAMPTZ NULL,
            numbers JSONB NULL,
            treaty_state VARCHAR(16) NULL,
            treaty_until TIMESTAMPTZ NULL,
            treaty_why VARCHAR(400) NULL,
            tried_at TIMESTAMPTZ NULL,
            last_error VARCHAR(400) NULL
        );
    """)
    op.execute("ALTER TABLE a2a_payment_authorizations ADD COLUMN IF NOT EXISTS currency VARCHAR(16) NULL;")
    op.execute("ALTER TABLE a2a_payment_authorizations ADD COLUMN IF NOT EXISTS payee_home_root VARCHAR(255) NULL;")
    op.execute("ALTER TABLE a2a_payment_authorizations ADD COLUMN IF NOT EXISTS cross_root JSONB NULL;")
    op.execute("ALTER TABLE a2a_payment_authorizations ADD COLUMN IF NOT EXISTS fx_route_id VARCHAR(64) NULL;")
    op.execute("ALTER TABLE a2a_payment_authorizations ADD COLUMN IF NOT EXISTS fx_transaction_id VARCHAR(128) NULL;")


def downgrade() -> None:
    """Drops the two tables; keeps the columns on purpose (see the module docstring)."""
    op.execute("DROP TABLE IF EXISTS cross_root_ledgers;")
    op.execute("DROP TABLE IF EXISTS cross_root_reservations;")
