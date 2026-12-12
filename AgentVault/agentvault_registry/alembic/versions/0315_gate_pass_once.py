"""V0684 83-EA: one gate pass per approval, held by the database: no two gate_pass links of the liability evidence name
the same approval.

A gate pass that a confirmation paid for names it (payload ->> 'presence_challenge_id'). The gate reads the chain before
it writes one, and holds the confirmation's row while it does (services.liability.verify_presence_citation); this unique
index refuses a second pass for one confirmation on any path, and the gate answers such a refusal as the confirmation
being spent (a 403), never a second pass. Passes that no confirmation paid for (presence not needed, a standing consent)
name none and are not in the index.

Before the index is built the existing passes are counted: a confirmation that two of them name stops the upgrade with
a message naming each one and its rows (mandate and sequence), so a roll finds them before the index fails mid-way.

Downgrade drops the index.

Revision ID: 0315_gate_pass_once
Revises: 0314_tutorial_achievements
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "0315_gate_pass_once"
down_revision = "0314_tutorial_achievements"
branch_labels = None
depends_on = None

INDEX = "uq_liab_evidence_gate_pass_challenge"
NAMED = "event_type = 'gate_pass' AND (payload ->> 'presence_challenge_id') IS NOT NULL"


def upgrade() -> None:
    bind = op.get_bind()
    twice = bind.execute(text(
        "SELECT payload ->> 'presence_challenge_id' AS challenge, count(*) AS passes, "
        "string_agg(mandate_id || '#' || seq::text, ', ' ORDER BY mandate_id, seq) AS rows "
        f"FROM liability_evidence WHERE {NAMED} "
        "GROUP BY 1 HAVING count(*) > 1 ORDER BY 1")).all()
    if twice:
        listed = "; ".join(f"{r.challenge}: {r.passes} passes ({r.rows})" for r in twice[:50])
        more = f"; and {len(twice) - 50} more" if len(twice) > 50 else ""
        raise RuntimeError(
            f"{INDEX} cannot be built: {len(twice)} confirmation(s) are named by more than one gate pass: "
            f"{listed}{more}. Read those rows before deciding what to do with them.")
    op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {INDEX} ON liability_evidence "
               f"((payload ->> 'presence_challenge_id')) WHERE {NAMED}")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
