"""V0683 83-SW: the findings inbox learns patterns across many accounts; the swarm scanner's tables.

forensic_findings (0306) gains what a pattern finding names beside a rail's count: which detector found it and in which
version, the window it read (its length) and when the first payment it counts was made, the account it is about
(`subject`), what it saw (`evidence`), a person's note, and when it was resolved and by whom; `alerted_at` records when the admins were told of it. Its status
keeps open and acked and may now also read resolved or dismissed (services/forensic_findings.py).

The swarm scanner's own tables (background_tasks/swarm_scanner.py):
  swarm_flows        payer -> payee payments read from this frame's ledger, kept for the scanner's windows and its
                     daily reading of what is ordinary here (a retention it prunes itself); one row per ledger event
  swarm_cursor       how far each ledger event name has been read
  swarm_exclusions   accounts and owners the scanner leaves out, each with the reason and who added it
  swarm_config       the scanner's settings, one row per version; the newest version is in force
  swarm_calibration  per day: what counts as a small payment and as a new account on this frame, and from what

Downgrade keeps everything: the exclusions, notes and settings are rows a person wrote, the code before this migration
reads none of these columns or tables, and upgrading again finds them in place (IF NOT EXISTS throughout).

Revision ID: 0312_swarm_findings
Revises: 0311_physical_mvp
"""
from alembic import op
from sqlalchemy import text

revision = "0312_swarm_findings"
down_revision = "0311_physical_mvp"
branch_labels = None
depends_on = None

STATEMENTS = (
    # forensic_findings comes from 0306; on a registry where the scanner ran before 0306 it was made at runtime with the
    # same columns, so ADD COLUMN IF NOT EXISTS fits both.
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS detector text",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS detector_version integer",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS window_seconds integer",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS first_payment_at timestamptz",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS subject text",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS evidence jsonb",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS note text",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS resolved_at timestamptz",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS resolved_by text",
    "ALTER TABLE forensic_findings ADD COLUMN IF NOT EXISTS alerted_at timestamptz",
    "CREATE INDEX IF NOT EXISTS ix_forensic_findings_status_detector ON forensic_findings (status, detector)",
    """
    CREATE TABLE IF NOT EXISTS swarm_flows (
      id             bigserial PRIMARY KEY,
      event_seq      bigint NOT NULL,
      event_type     text NOT NULL,
      at             timestamptz NOT NULL,
      payer          text NOT NULL,
      payee          text NOT NULL,
      amount         numeric(36,18) NOT NULL,
      amount_out     numeric(36,18),
      unit_out       text,
      transaction_id text,
      swap_id        text,
      CONSTRAINT uq_swarm_flows_event_seq UNIQUE (event_seq)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_swarm_flows_at ON swarm_flows (at)",
    "CREATE INDEX IF NOT EXISTS ix_swarm_flows_payee_at ON swarm_flows (payee, at)",
    "CREATE INDEX IF NOT EXISTS ix_swarm_flows_payer_at ON swarm_flows (payer, at)",
    """
    CREATE TABLE IF NOT EXISTS swarm_cursor (
      event_name  text PRIMARY KEY,
      last_seq    bigint NOT NULL,
      updated_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS swarm_exclusions (
      id          bigserial PRIMARY KEY,
      kind        text NOT NULL CHECK (kind IN ('agent', 'developer')),
      value       text NOT NULL,
      reason      text NOT NULL,
      created_at  timestamptz NOT NULL DEFAULT now(),
      created_by  text,
      CONSTRAINT uq_swarm_exclusions_kind_value UNIQUE (kind, value)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS swarm_config (
      version     serial PRIMARY KEY,
      config      jsonb NOT NULL,
      note        text,
      created_at  timestamptz NOT NULL DEFAULT now(),
      created_by  text
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS swarm_calibration (
      day           date PRIMARY KEY,
      small_amount  numeric(36,18) NOT NULL,
      new_hours     numeric(10,2) NOT NULL,
      basis         jsonb NOT NULL,
      computed_at   timestamptz NOT NULL DEFAULT now()
    )
    """,
)


def upgrade() -> None:
    bind = op.get_bind()
    for sql in STATEMENTS:
        bind.execute(text(sql))


def downgrade() -> None:
    # Everything stays (see the module docstring).
    pass
