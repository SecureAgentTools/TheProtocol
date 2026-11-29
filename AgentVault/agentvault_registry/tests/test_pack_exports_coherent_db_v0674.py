"""V0674 74-X25 (order gwo_91236f91f0673f4151079a95; DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md section 3.7, coherence rule 3): the verifier's pack_exports_coherent on a REAL Postgres,
through the verifier's own reader (verifier/facts.py::NodeSources), the real builder and, when OPA_VERIFIER_BIN and OPA_VERIFIER_POLICY_DIR are set, the real Rego.

  pack_exports_coherent  no card of an organization was served IN FULL (the feed's served-log, org_card_exports, mig 0256) to a peer whose region some ENFORCED pack of it, as it
                         stood when the row was written, does not name. A peer that declared no region is named by none (what cannot be verified fails closed).

Pinned: the reader returns the served rows grouped by region and the packs' regions of that moment (tombstones are what the rule allows and are not judged); a row written under
regions that the organization later narrowed is still judged against the regions it was written under (an edit of the pack never turns a lawful row into a breach); an organization
whose residency rule is not enforced here (a shadow pack, no pack, the frame's shadow or off) is not judged at all; a log row whose rules cannot be read makes the rule unmeasured
on that node, never a clean answer; a clean node raises nothing and breaking ONE row raises exactly this rule's alert.
Skipped unless OPA_VERIFIER_TEST_DB names a throwaway database it may WIPE. Skipped, never silently passed.
RED before: the verifier has no such rule and no such reader.
"""
from __future__ import annotations

import datetime as dt
import json
import os

import pytest

# this file skips itself first: importing the P7 harness below would raise ITS module-level skip, which the CI allowance counts against THAT file
if not os.environ.get("OPA_VERIFIER_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set OPA_VERIFIER_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_pack_coherent_db_v0673 import ORG, NOW, Src, maker, opa  # noqa: E402, F401 - `maker` and `opa` are fixtures; the rest is the P7 harness

from agentvault_registry import models  # noqa: E402
from agentvault_registry.verifier import facts, rules, runner  # noqa: E402

RESIDENCY = {"supervisor": {"data_residency": {"regions": ["de", "be"], "mode": "enforce"}}}
RULE = "pack_exports_coherent"


async def _seed(maker, *, packs=None, rows=()):
    """One organization with a residency pack and the served-log rows given as (outcome, region, rules, count)."""
    async with maker() as s:
        s.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Sessions", slug="sessions", owner_id=1, is_active=True,
                                  settings={"compliance_packs": RESIDENCY if packs is None else packs}))
        s.add(models.Organization(id="org-b", name="Other", slug="other", owner_id=1, is_active=True, settings={}))
        await s.flush()
        n = 0
        for outcome, region, rules_, count in rows:
            for _ in range(count):
                n += 1
                s.add(models.OrgCardExport(org_id=ORG, card_id=f"card-{n}", agent_did=f"did:theprotocol:a.example:{n:032d}", card_version=f"v{n}", peer="spiffe://p.example/registry/p",
                                           peer_name="P", peer_trust_domain="p.example", outcome=outcome, pack="supervisor", region=region,
                                           rules=rules_ if rules_ is not None else [{"pack": "supervisor", "regions": ["de", "be"]}],
                                           at=NOW - dt.timedelta(hours=n)))
        await s.commit()


CLEAN = [("served", "be", None, 3), ("served", "de-by", None, 2), ("tombstone", "us", None, 4), ("tombstone", None, None, 1)]


async def _verdict(opa, monkeypatch):
    monkeypatch.setattr(runner, "RULES", {k: v for k, v in rules.RULES.items() if k == RULE})
    return await runner.run_once(Src(), opa)


async def test_the_reader_groups_the_served_rows_with_the_regions_they_were_written_under(maker):
    await _seed(maker, rows=CLEAN)
    (sid, f), = await Src().subjects(RULE, "n1")
    assert sid == f"org:{ORG}"
    got = sorted((g["region"], g["n"]) for g in f["groups"])
    assert got == [("be", 3), ("de-by", 2)], got                          # only what was served in full: the six tombstones are not judged
    assert all(g["rules"] == [{"pack": "supervisor", "regions": ["de", "be"]}] for g in f["groups"])


async def test_a_pack_narrowed_later_is_still_judged_by_the_regions_each_row_was_written_under(maker):
    await _seed(maker, packs={"supervisor": {"data_residency": {"regions": ["fr"], "mode": "enforce"}}}, rows=[("served", "be", None, 2)])
    (_sid, f), = await Src().subjects(RULE, "n1")
    assert f["groups"] == [{"region": "be", "rules": [{"pack": "supervisor", "regions": ["de", "be"]}], "n": 2}]


async def test_an_organization_whose_residency_rule_is_not_enforced_here_is_not_judged(maker):
    await _seed(maker, packs={"supervisor": {"data_residency": {"regions": ["de"], "mode": "shadow"}}}, rows=[("served", "us", None, 5)])
    assert await Src().subjects(RULE, "n1") == []                         # a shadow rule promises nothing to judge
    assert await Src("shadow").subjects(RULE, "n1") == []                 # the frame's shadow: nothing acts enforced
    assert await Src("off").subjects(RULE, "n1") == []


async def test_an_organization_with_no_residency_pack_is_not_judged_even_with_old_rows(maker):
    await _seed(maker, packs={"supervisor": {"retention": {"chat_message_days": 7, "mode": "enforce"}}}, rows=[("served", "us", None, 5)])
    assert await Src().subjects(RULE, "n1") == []


async def test_a_log_row_whose_rules_cannot_be_read_makes_the_rule_unmeasured_never_clean(maker):
    await _seed(maker, rows=[("served", "be", [{"pack": "supervisor", "regions": "de"}], 1)])        # the regions are not a list
    with pytest.raises(facts.Unmeasured) as e:
        await Src().subjects(RULE, "n1")
    assert "could not be read" in str(e.value)


async def test_a_clean_node_raises_nothing_and_the_rule_judged_the_organization(maker, opa, monkeypatch):
    await _seed(maker, rows=CLEAN)
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {RULE: 0} and res.subjects == {RULE: 1}, (res.violations, res.subjects)
    assert res.errors == {RULE: 0} and res.unmeasured == res.errors


@pytest.mark.parametrize("what,row", [
    ("a card served to a region outside the enforced regions", ("served", "us", None, 1)),
    ("a card served to a peer that declared no region", ("served", None, None, 1)),
    ("a subdivision of a country the pack does not name", ("served", "fr-idf", None, 1)),
    ("a card served outside one of two enforced packs", ("served", "be", [{"pack": "a", "regions": ["be"]}, {"pack": "b", "regions": ["de"]}], 1)),
])
async def test_each_seeded_breach_raises_exactly_this_rules_alert(maker, opa, monkeypatch, what, row):
    await _seed(maker, rows=CLEAN + [row])
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {RULE: 1}, (what, res.violations)
    (finding,) = res.findings
    assert finding["subject"] == f"org:{ORG}" and finding["input"] == {"served_count": 6, "breach_count": 1}, finding


async def test_a_tombstone_outside_the_regions_is_no_breach_it_is_what_the_rule_asks_for(maker, opa, monkeypatch):
    await _seed(maker, rows=[("tombstone", "us", None, 3), ("tombstone", None, None, 2)])
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {RULE: 0} and res.subjects == {RULE: 1}


async def test_the_same_rows_with_the_packs_regions_as_they_were_written_stay_clean_after_a_narrowing(maker, opa, monkeypatch):
    await _seed(maker, packs={"supervisor": {"data_residency": {"regions": ["fr"], "mode": "enforce"}}}, rows=CLEAN)
    res = await _verdict(opa, monkeypatch)
    assert res.violations == {RULE: 0} and res.subjects == {RULE: 1}


async def test_an_unreadable_row_is_counted_unmeasured_not_a_violation(maker, opa, monkeypatch):
    await _seed(maker, rows=[("served", "be", [{"pack": "supervisor", "regions": "de"}], 1)])
    res = await _verdict(opa, monkeypatch)
    assert res.unmeasured == {RULE: 1} and res.violations == {RULE: 0}
