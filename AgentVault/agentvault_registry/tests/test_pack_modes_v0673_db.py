"""V0673 73-P1 on a REAL Postgres (order gwo_7391033ce6873b33b6b47f4f): a pack voted through the content-change rail is stored with its modes and read back through services/pack_rules
under the frame's switch; a pack stored before the modes reads as shadow; a 3650-day audit retention is refused at the route (422, naming the frame's cap) and writes nothing.

The world (an organization, its line, its deciders, the content-change routes) is test_content_changes_v0667_db's, so the pack meets the same rail a member's proposal meets.
"""
from __future__ import annotations

import json
import os

import pytest

# this file's own skip, before the import below: a skip raised inside the imported module is counted against THAT file in CI's skip census
# (tests/test_ci_skip_rule_every_file_v0671.py), so the same gate is asked here first
if not os.environ.get("CODE_DISTRIBUTIONS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set CODE_DISTRIBUTIONS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_content_changes_v0667_db import counts, deciders_vote_for, propose, settings, vote_all, world  # noqa: F401  (world is the fixture)

from agentvault_registry.services import pack_rules as pr


@pytest.fixture(autouse=True)
def _frame(monkeypatch):
    for k in ("COMPLIANCE_PACKS_MODE", "AUDIT_LOG_RETENTION_DAYS"):
        monkeypatch.delenv(k, raising=False)


@pytest.mark.asyncio
async def test_a_voted_pack_is_stored_with_its_modes_and_read_back_under_the_frames_switch(world, monkeypatch):
    w = world
    rules = {"approval_thresholds": {"payment_amount": 100, "mode": "enforce"}, "retention": {"chat_message_days": 7}}
    cid = (await propose(w, "compliance_pack", "board-rules", {"rules": rules})).json()["id"]
    assert (await vote_all(w, cid, await deciders_vote_for(w))).json()["state"] == "applied"
    stored = await settings(w)
    assert stored["compliance_packs"]["board-rules"] == {"approval_thresholds": {"payment_amount": 100, "mode": "enforce"},
                                                         "retention": {"chat_message_days": 7, "mode": "shadow"}}
    assert pr.rule_entries(stored, "approval_thresholds") == []                                  # the frame's default: off, nothing acts
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")
    assert pr.rule_entries(stored, "approval_thresholds") == [pr.RuleEntry("board-rules", {"payment_amount": 100}, "shadow")]
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    assert pr.rule_entries(stored, "approval_thresholds") == [pr.RuleEntry("board-rules", {"payment_amount": 100}, "enforce")]
    assert pr.rule_entries(stored, "retention") == [pr.RuleEntry("board-rules", {"chat_message_days": 7}, "shadow")]


@pytest.mark.asyncio
async def test_a_pack_stored_before_the_modes_reads_as_shadow(world):
    """A pack voted before V0673 (no mode, an audit retention above today's cap) as it sits in the organization's settings row."""
    from agentvault_registry.models import Organization
    w = world
    async with w.maker() as s:
        o = await s.get(Organization, w.org)
        o.settings = {**json.loads(json.dumps(o.settings or {})),
                      "compliance_packs": {"eu-retention": {"approval_thresholds": {"payment_amount": 500}, "retention": {"audit_log_days": 2555}}}}
        await s.commit()
    stored = await settings(w)
    assert pr.rule_entries(stored, "approval_thresholds", frame="enforce") == [pr.RuleEntry("eu-retention", {"payment_amount": 500}, "shadow")]
    assert pr.rule_entries(stored, "retention", frame="enforce") == [pr.RuleEntry("eu-retention", {"audit_log_days": 365}, "shadow")]


@pytest.mark.asyncio
async def test_a_3650_day_audit_retention_is_refused_at_the_route_naming_the_cap_and_writes_nothing(world):
    w = world
    start, before = await counts(w), await settings(w)
    r = await propose(w, "compliance_pack", "eu-retention", {"rules": {"retention": {"audit_log_days": 3650}}})
    assert r.status_code == 422 and r.json()["code"] == "checker_refused", r.text
    assert "at most 365 days on this frame" in r.json()["detail"], r.json()["detail"]
    assert await counts(w) == start and await settings(w) == before
