"""V0690 90-NF: what a restart must not forget.

said_once keeps the marks of what was said once (background_tasks/push_notify.py): the cache has no disk. A row lives until
its time runs out and is then cleared by the claim itself.

reactor_places and reactor_seen keep, for every reactor of the event store, up to where it has read and which events it has
handled (background_tasks/reactor_store.py), beside the cache that held both alone.

teg_partners_removed keeps which partners were taken off the ledger's list and not added here since
(background_tasks/reactor_helpers.py).

Adds only. The downgrade keeps everything: an earlier image ignores it.

Revision ID: 0347_restart_memory
Revises: 0344_hand_in_again
"""
from alembic import op

revision = "0347_restart_memory"
down_revision = "0344_hand_in_again"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE IF NOT EXISTS said_once (once_key TEXT PRIMARY KEY, expires_at TIMESTAMPTZ NOT NULL)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_said_once_expires_at ON said_once (expires_at)")
    op.execute("CREATE TABLE IF NOT EXISTS reactor_places (reactor TEXT PRIMARY KEY, read_to TIMESTAMPTZ NOT NULL, "
               "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    op.execute("CREATE TABLE IF NOT EXISTS reactor_seen (reactor TEXT NOT NULL, event_id TEXT NOT NULL, "
               "seen_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (reactor, event_id))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_reactor_seen_reactor_at ON reactor_seen (reactor, seen_at)")
    op.execute("CREATE TABLE IF NOT EXISTS teg_partners_removed (partner_key TEXT PRIMARY KEY, teg_id TEXT NOT NULL, "
               "until_heard BOOLEAN NOT NULL DEFAULT false, removed_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
               "heard_at TIMESTAMPTZ)")


def downgrade() -> None:
    pass
