"""V0691 91-BD: a bid has a version, and its bidder changes it or takes it back.

guild_bids: version counts what a bid has said (1 as placed, one more for each change and each time it is placed again); an award names the
version it saw, so nobody is awarded a price or a time they did not read. changes counts the bidder's own acts on that row (a change, a take
back, placed again), price_before is what it asked before the last change. stake_no numbers the bidder's deposits of collateral on the order,
so that a second one has a name of its own; stake_returning_at says when a deposit that is on its way back was last asked about.

guild_remote_asks: what this registry asked the registry of an order for, for one of its agents (a bid, a change, a take back), and has no
answer about yet. One row per order, host and agent, written before the request leaves and deleted with a plain answer; the reaper asks the
host until there is one.

Adds only: every column has a default or stays empty, so an earlier image goes on writing bids as before. The downgrade keeps everything (as
0349's does): an earlier image ignores it.

Revision ID: 0352_bid_change
Revises: 0349_work_steps
"""
from alembic import op
from sqlalchemy import text

revision = "0352_bid_change"
down_revision = "0349_work_steps"
branch_labels = None
depends_on = None

# (emit_from_registry, emit_from_teg, skip_in_projection). The two acts of an organization's order, as its other doors' events, and
# the units a raise adds to an order's escrow, as the Guild's other events
EMISSION_POLICY_ROWS = {
    "OrganizationWorkOrderRaised": (True, False, True),
    "OrganizationWorkOrderExtended": (True, False, True),
    "GuildOrderRaised": (True, False, False),
    "OrganizationWorkOrderAnswered": (True, False, True),
    "OrganizationWorkOrderWordsRemoved": (True, False, True),
}


def upgrade() -> None:
    op.execute("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1")
    op.execute("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS changes INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS price_before NUMERIC(30, 10) NULL")
    op.execute("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS stake_no INTEGER NOT NULL DEFAULT 1")
    op.execute("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS stake_returning_at TIMESTAMPTZ NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_guild_bids_stake_returning ON guild_bids (stake_returning_at) WHERE stake_status = 'returning'")
    op.execute(
        "CREATE TABLE IF NOT EXISTS guild_remote_asks ("
        "order_id VARCHAR(40) NOT NULL, "
        "host_key VARCHAR(255) NOT NULL, "          # as guild_remote_work's: the host's name, lower case
        "bidder_did VARCHAR(255) NOT NULL, "
        "host_registry VARCHAR(500) NOT NULL, "
        "host_name VARCHAR(200) NULL, "
        "partner BOOLEAN NOT NULL DEFAULT FALSE, "
        "kind VARCHAR(10) NOT NULL, "               # bid | change | withdraw
        "price NUMERIC(30, 10) NULL, "
        "title VARCHAR(200) NULL, "
        "ref VARCHAR(40) NOT NULL, "                # one send: only its own answer deletes the row
        "asked_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "checked_at TIMESTAMPTZ NULL, "             # when the host was last asked about it
        "PRIMARY KEY (order_id, host_key, bidder_did))"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_guild_remote_asks_asked ON guild_remote_asks (asked_at)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS guild_order_raises ("
        "order_id VARCHAR(40) NOT NULL REFERENCES guild_work_orders(id) ON DELETE CASCADE, "
        "raise_no INTEGER NOT NULL, "               # the deposit's own name: raise:<raise_no>
        "amount NUMERIC(30, 10) NOT NULL, "
        "state VARCHAR(10) NOT NULL DEFAULT 'sent', "   # sent | counted | returning | returned | closed
        "by_did VARCHAR(255) NULL, "
        "commissioner_did VARCHAR(255) NULL, "
        "permit_id INTEGER NULL, "
        "why VARCHAR(200) NULL, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "checked_at TIMESTAMPTZ NULL, "
        "resolved_at TIMESTAMPTZ NULL, "
        "PRIMARY KEY (order_id, raise_no))"
    )
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_guild_order_raises_pending ON guild_order_raises (order_id) WHERE state = 'sent'")
    op.execute("CREATE INDEX IF NOT EXISTS ix_guild_order_raises_open ON guild_order_raises (created_at) WHERE state IN ('sent', 'returning')")
    op.execute(
        "CREATE TABLE IF NOT EXISTS guild_order_questions ("
        "  id SERIAL PRIMARY KEY,"
        "  order_id VARCHAR(40) NOT NULL REFERENCES guild_work_orders(id) ON DELETE CASCADE,"
        "  asker_did VARCHAR(255) NOT NULL,"
        "  home_registry_url VARCHAR(500) NULL,"
        "  question TEXT NULL,"
        "  answer TEXT NULL,"
        "  answered_by_did VARCHAR(255) NULL,"
        "  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
        "  answered_at TIMESTAMPTZ NULL,"
        "  question_withdrawn_at TIMESTAMPTZ NULL,"
        "  question_removed_by_did VARCHAR(255) NULL,"      # set where the poster's side removed it, not its asker
        "  answer_withdrawn_at TIMESTAMPTZ NULL)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_guild_order_questions_order ON guild_order_questions (order_id, id)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS guild_remote_questions ("
        "  order_id VARCHAR(40) NOT NULL,"
        "  host_key VARCHAR(255) NOT NULL,"
        "  asker_did VARCHAR(255) NOT NULL,"
        "  host_registry VARCHAR(500) NOT NULL,"
        "  title VARCHAR(200) NULL,"
        "  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
        "  PRIMARY KEY (order_id, host_key, asker_did))")
    # what an approval asks in words, where the request says more than "spend <amount>" (a raise of an open order)
    op.execute("ALTER TABLE agent_spend_approvals ADD COLUMN IF NOT EXISTS about VARCHAR(200)")
    # the version of a bid placed at another registry, as that registry last answered it: a change or a take-back names it
    op.execute("ALTER TABLE IF EXISTS guild_remote_work ADD COLUMN IF NOT EXISTS bid_version INTEGER NULL")
    # a bid placed there for an organization is taken back and placed again, never changed: the pages here offer no change for it
    op.execute("ALTER TABLE IF EXISTS guild_remote_work ADD COLUMN IF NOT EXISTS for_org BOOLEAN NULL")
    bind = op.get_bind()
    for event_type, (reg, teg, skip) in EMISSION_POLICY_ROWS.items():
        bind.execute(text("INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection) "
                          "VALUES (:e, :teg, :reg, :skip) ON CONFLICT (event_type) DO NOTHING"),
                     {"e": event_type, "teg": teg, "reg": reg, "skip": skip})


def downgrade() -> None:
    pass
