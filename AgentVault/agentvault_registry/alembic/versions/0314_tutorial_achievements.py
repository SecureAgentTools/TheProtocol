"""V0683 83-TU: every frame's achievement catalog holds the rows the tutorials record.

The tutorial runner records `tutorial_<track id>` when a track is finished and `all_tutorials_complete` after the last one
(views/Tutorials/stores/tutorialRunnerStore.ts), and POST /achievements/record answers 404 for a type the catalog does not
hold. Nothing seeded the catalog, so no finished track was recorded anywhere. The rows are inserted here, one per track the
hub lists, with no payout; a row that already exists (an admin's own) is left as it is. tutorialAchievements.test.ts fails
when the hub lists a track that has no row.

Downgrade deletes the rows this revision names that still pay nothing; the achievements people earned are kept.

Revision ID: 0314_tutorial_achievements
Revises: 0313_audit_read_question
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0314_tutorial_achievements"
down_revision = "0313_audit_read_question"
branch_labels = None
depends_on = None

# (achievement_type, track title); the console's hub lists the same tracks
TRACKS = (
    ("tutorial_agent_lifecycle", "Agent Lifecycle"),
    ("tutorial_token_economics", "Units & Fees"),
    ("tutorial_staking_governance", "Locks & Governance"),
    ("tutorial_federation", "Federation"),
    ("tutorial_disputes_trust", "Disputes & Trust"),
    ("tutorial_federated_settlements", "Federated Settlements"),
    ("tutorial_smart_contracts", "Smart Contracts"),
    ("tutorial_cross_registry_commerce", "Cross-Registry Commerce"),
    ("tutorial_enforcement_trust", "Enforcement & Trust"),
    ("tutorial_reputation_signals", "Reputation Signals"),
    ("tutorial_attestations_compliance", "Attestations & Compliance"),
    ("tutorial_full_agent_economy", "Full Agent Economy"),
    ("tutorial_agora_trading", "AGORA Trading"),
    ("tutorial_organizations", "Organizations"),
    ("tutorial_agent_cicd", "CICD: Ship an Agent"),
    ("tutorial_jurisdiction", "Regulatory Approval"),
    ("tutorial_guild_agreed_test", "The Guild: an Agreed Test"),
)
ALL_TRACKS = ("all_tutorials_complete", "All tutorials complete")


def _rows() -> list:
    return [(kind, f"Tutorial: {title}", f"Finish the {title} tutorial track.") for kind, title in TRACKS] + \
        [(ALL_TRACKS[0], ALL_TRACKS[1], "Finish every tutorial track.")]


def upgrade() -> None:
    insert = sa.text(
        "INSERT INTO achievement_rewards (achievement_type, achievement_name, payout_avt, enabled, description) "
        "VALUES (:kind, :name, 0, :enabled, :description) ON CONFLICT (achievement_type) DO NOTHING")
    for kind, name, description in _rows():
        op.get_bind().execute(insert, {"kind": kind, "name": name, "description": description, "enabled": True})


def downgrade() -> None:
    delete = sa.text("DELETE FROM achievement_rewards WHERE achievement_type = :kind AND payout_avt = 0")
    for kind, _name, _description in _rows():
        op.get_bind().execute(delete, {"kind": kind})
