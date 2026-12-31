"""V0691 91-AO: since when an agent belongs to an organization.

agent_organization_times: one row for each time an agent spent in an organization (from, until). The database writes it itself with
every change of agents.organization_id (a new agent, a change, a deletion), so no place in the code can forget it. No foreign keys:
the list outlives the agent and the organization. The first rows are the agents in an organization on the day this starts, with the
day of their accepted join request where there is one; where the organization's record names a later assignment, a step after the
start writes that day in (services/org_times.py). A first row without a day stands for "since before this day".

The rules in the database stay when an earlier image runs again, so no day is lost.

Revision ID: 0364_agent_org_times
Revises: 0361_limit_tests
"""
from alembic import op

revision = "0364_agent_org_times"
down_revision = "0361_limit_tests"
branch_labels = None
depends_on = None

_TABLE = """
CREATE TABLE IF NOT EXISTS agent_organization_times (
    id              BIGSERIAL    PRIMARY KEY,
    agent_did       VARCHAR(255) NOT NULL,
    organization_id VARCHAR(255) NOT NULL,
    since           TIMESTAMPTZ,
    until           TIMESTAMPTZ,
    first_row       BOOLEAN      NOT NULL DEFAULT false,
    day_sought      BOOLEAN      NOT NULL DEFAULT false
)
"""

# One function for the three changes. A row left open for the agent is closed before a new one begins, so the list never stops a
# change to the agent.
_WRITE = """
CREATE OR REPLACE FUNCTION agent_organization_times_write() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        UPDATE agent_organization_times SET until = now() WHERE agent_did = OLD.did AND until IS NULL;
        RETURN NULL;
    END IF;
    UPDATE agent_organization_times SET until = now() WHERE agent_did = NEW.did AND until IS NULL;
    IF NEW.organization_id IS NOT NULL THEN
        INSERT INTO agent_organization_times (agent_did, organization_id, since) VALUES (NEW.did, NEW.organization_id, now());
    END IF;
    RETURN NULL;
END
$$
"""

_TRIGGERS = (
    ("agents_org_times_new", "AFTER INSERT ON agents FOR EACH ROW WHEN (NEW.organization_id IS NOT NULL)"),
    ("agents_org_times_moved",
     "AFTER UPDATE OF organization_id ON agents FOR EACH ROW WHEN (OLD.organization_id IS DISTINCT FROM NEW.organization_id)"),
    ("agents_org_times_gone", "AFTER DELETE ON agents FOR EACH ROW WHEN (OLD.organization_id IS NOT NULL)"),
)

_FIRST = """
INSERT INTO agent_organization_times (agent_did, organization_id, since, first_row)
SELECT a.did, a.organization_id,
       (SELECT max(r.decided_at) FROM organization_agent_requests r
         WHERE r.agent_did = a.did AND r.organization_id = a.organization_id AND r.status = 'accepted'),
       true
  FROM agents a
 WHERE a.organization_id IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM agent_organization_times t WHERE t.agent_did = a.did)
"""


def upgrade() -> None:
    op.execute(_TABLE)
    op.execute("CREATE INDEX IF NOT EXISTS ix_agent_organization_times_org ON agent_organization_times (organization_id)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_organization_times_open ON agent_organization_times (agent_did) "
               "WHERE until IS NULL")
    op.execute(_WRITE)
    for name, when in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON agents")
        op.execute(f"CREATE TRIGGER {name} {when} EXECUTE FUNCTION agent_organization_times_write()")
    op.execute(_FIRST)


def downgrade() -> None:
    # Deliberate no-op: an earlier image reads none of it, and the list goes on by itself while it runs.
    pass
