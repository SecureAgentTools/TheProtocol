"""V0688 88-LN: the rule on the names of agents is part of the database, not a statement run by hand.

The table agents refuses, in the database itself, a row that is not an agent:

  1. every agent has a DID, and never one of the ledger's own accounts' names nor a developer's wallet's;
  2. a client id of the form agent_ and eight characters (only an import, a clone and a restore give that out) goes with a DID as this registry
     gives them out: its own name in it or none, then a uuid, and the two endings of the older clones and of the import that renames.

The rule has stood by hand on every registry of ours since 2026-12-20 under the name agents_did_form. This migration puts the same rule under
the same name: a registry that has it keeps it (it is dropped by name and added again, in one transaction), and a registry that is born now is
born with it. The registry's own name in its DIDs is read from DID_ISSUER_NAMESPACE at the time the migration runs, as the statement did; a
registry without that setting passes only DIDs without a name in them.

A row that stands in the table and breaks the rule stops the migration before anything is changed (the ids are in the error): the rule is not
added over rows it would refuse, and it is not added as one that only looks at new rows.

The downgrade keeps the rule on purpose (as the downgrades of 0323 to 0325 keep what they added): nothing an older image writes breaks it, and a
rollback that took it out would open the table again to the names it exists to keep out. Taking it out by hand:
ALTER TABLE agents DROP CONSTRAINT agents_did_form.

Revision ID: 0328_agent_names_rule
Revises: 0327_agent_key_sign_in
"""
import os
import re

from alembic import op

revision = "0328_agent_names_rule"
down_revision = "0327_agent_key_sign_in"
branch_labels = None
depends_on = None

RULE_NAME = "agents_did_form"
# the names that are never an agent: the ledger's own accounts and a developer's wallet
NEVER = r"^teg:|^did:teg:|teg_system|^did:theprotocol:[^:]*_at_"
# the client id that only an import, a clone and a restore give out
AN_IMPORT = r"^agent_[0-9a-f]{8}$"
OWN_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?([.][a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def own_name() -> str:
    """This registry's name in its DIDs ('' where it is not set); a value that is no name is an error, never a pattern."""
    raw = (os.environ.get("DID_ISSUER_NAMESPACE") or "").strip().lower()
    if raw and not OWN_NAME.match(raw):
        raise RuntimeError(f"DID_ISSUER_NAMESPACE={raw!r} is not a name like eu.example.org: the rule on the names of agents is not added")
    return raw


def own_form(own: str) -> str:
    """A DID as this registry gives them out: its own name or none, then a uuid (or its first four groups), and the older clones' endings."""
    named = "" if not own else "(" + own.replace(".", "[.]") + ":)?"
    return ("^did:(theprotocol|cos):" + named
            + "([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}(-[0-9a-f]{12})?)(_(clone|imported)_[0-9]{14})*$")


def rule(own: str) -> str:
    """The rule as SQL: one text, used by the check over the rows that stand and by the constraint, so they cannot differ."""
    def lit(text):
        return "'" + text.replace("'", "''") + "'"
    return f"(did ~ '^did:' AND did !~* {lit(NEVER)} AND (client_id !~ {lit(AN_IMPORT)} OR did ~ {lit(own_form(own))}))"


def upgrade() -> None:
    conn = op.get_bind()
    sql = rule(own_name())
    # the statements carry patterns with colons and brackets: sent as they are, never read for bind parameters
    broken = conn.exec_driver_sql(f"SELECT id FROM agents WHERE NOT {sql} ORDER BY id LIMIT 21").fetchall()
    if broken:
        shown = ", ".join(str(row[0]) for row in broken[:20]) + (" and more" if len(broken) > 20 else "")
        raise RuntimeError(f"the rule on the names of agents is not added: rows of agents break it (ids {shown}); nothing was changed")
    conn.exec_driver_sql(f"ALTER TABLE agents DROP CONSTRAINT IF EXISTS {RULE_NAME}")
    conn.exec_driver_sql(f"ALTER TABLE agents ADD CONSTRAINT {RULE_NAME} CHECK {sql}")


def downgrade() -> None:
    """Keeps the rule on purpose (see the module docstring)."""
