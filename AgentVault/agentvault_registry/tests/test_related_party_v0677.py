"""V0677 77-R1 (order gwo_23911e4fa4771b21685bab5a; DESIGN_2026-11-25_INHOUSE_WORK.md, part R1): one related-party rule, in one place.

The design's table of cases, each answered by services/related_party.relate: the same developer, two colleagues of one organization, the
treasury hiring its own agent, the treasury paying its declared firm on another registry (and the same firm undeclared), a stranger here, a
stranger elsewhere with and without an owner reference. Declared firms, declared links and owner references are part R5's data; the rule
takes them now, so R5 only supplies them.

And the four checks that ask "is this party independent?" ask it: the Guild's self-dealing check, governed code's own-bounty check and the
workflows' independent_of decide by the rule's answer (with the rule forced to answer otherwise, their decision follows), and the bond's
raters read the rule's SQL twin. Each keeps its own strictness: self-dealing and own bounty refuse the same developer only, independent_of
fails an owner it cannot see, the bond counts a rater from another registry. Red before: no module related_party.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.services import related_party as rp
from agentvault_registry.services.related_party import Side

P = Side(did="did:a:poster", known=True, developer_id=1, org_id=None)
SAME_DEV = Side(did="did:a:mine", known=True, developer_id=1)
COLLEAGUE = Side(did="did:a:colleague", known=True, developer_id=2, org_id="org-a")
STRANGER = Side(did="did:a:stranger", known=True, developer_id=3, org_id="org-z")
ELSEWHERE = Side(did="did:b:someone", known=False, home="https://b.example")
ELSEWHERE_STATED = Side(did="did:b:someone", known=False, home="https://b.example", owner_ref=("https://b.example", 41))


def _answer(rel):
    return (rel.answer, rel.because)


def test_the_designs_table_of_cases():
    poster_in_org = Side(did="did:a:poster", known=True, developer_id=1, org_id="org-a")
    treasury = Side(did="did:a:treasury", known=True, developer_id=1, treasury_of="org-a")
    member = Side(did="did:a:member", known=True, developer_id=2, org_id="org-a")
    cases = [
        (rp.relate(P, SAME_DEV), ("same_developer", "same_developer:worker")),
        (rp.relate(poster_in_org, COLLEAGUE), ("same_organization", "same_organization:org_at_award")),
        (rp.relate(treasury, member), ("same_organization", "same_organization:treasury_hires_its_member")),
        (rp.relate(treasury, ELSEWHERE, payee_org_id="firm-b", payee_home="https://b.example",
                   declared_firms=[("https://b.example", "firm-b")]),
         ("same_organization", "same_organization:treasury_pays_its_declared_firm")),
        (rp.relate(treasury, ELSEWHERE, payee_org_id="firm-b", payee_home="https://b.example"),
         ("not_stated", "not_stated:worker_homed_elsewhere")),
        (rp.relate(P, STRANGER), ("unrelated", "unrelated:owners_differ")),
        (rp.relate(P, ELSEWHERE), ("not_stated", "not_stated:worker_homed_elsewhere")),
        (rp.relate(P, ELSEWHERE_STATED), ("unrelated", "unrelated:owners_differ")),
        (rp.relate(P, ELSEWHERE_STATED, declared_links=[("https://b.example", 41)]), ("same_developer", "same_developer:declared_link")),
    ]
    for got, want in cases:
        assert _answer(got) == want, (got, want)


def test_the_paid_side_counts_too():
    assert _answer(rp.relate(P, STRANGER, payee=SAME_DEV)) == ("same_developer", "same_developer:payee")
    assert _answer(rp.relate(P, STRANGER, payee_org_id="org-mine", payee_org_owner=1)) == ("same_developer", "same_developer:payee_org_owner")
    treasury = Side(did="did:a:treasury", known=True, developer_id=1, treasury_of="org-a")
    assert _answer(rp.relate(treasury, STRANGER, payee_org_id="org-a")) == ("same_organization", "same_organization:treasury_pays_its_org")
    poster_in_org = Side(did="did:a:poster", known=True, developer_id=1, org_id="org-p")
    assert _answer(rp.relate(poster_in_org, STRANGER, payee_org_id="org-p")) == ("same_organization", "same_organization:pays_the_posters_org")
    assert _answer(rp.relate(P, STRANGER, payee=ELSEWHERE)) == ("not_stated", "not_stated:payee_homed_elsewhere")


def test_nothing_is_guessed_and_an_unknown_poster_is_not_stated():
    assert rp.relate(Side(did="did:b:poster", known=False), STRANGER).answer == "not_stated"
    assert rp.relate(Side(), Side()).answer == "not_stated"


def test_the_basis_names_the_facts_and_never_a_developer_number_a_name_or_an_address():
    rel = rp.relate(P, ELSEWHERE_STATED, declared_links=[("https://b.example", 41)])
    b = rel.basis()
    assert b["rule"] == "related_party/1" and b["because"] == "same_developer:declared_link"
    assert b["worker_home"] == "https://b.example" and b["worker_owner_stated"] is True
    flat = repr(b)
    assert "41" not in flat and "@" not in flat, flat
    for basis in (b, rp.relate(P, STRANGER).basis()):        # no developer number among the values (True == 1 in Python: ints only)
        assert not [v for v in basis.values() if isinstance(v, int) and not isinstance(v, bool)], basis


def test_two_owners_by_number():
    assert rp.relate_developers(5, 5).answer == "same_developer"
    assert rp.relate_developers(5, 6).answer == "unrelated"
    assert rp.relate_developers(None, 6).answer == "not_stated"


# --- the four checks ask the rule --------------------------------------------------------------------------------------------

def _force(monkeypatch, answer):
    monkeypatch.setattr(rp, "relate", lambda *a, **k: rp.Relation(answer, f"{answer}:forced"))


async def test_the_guild_self_dealing_check_decides_by_the_rule(monkeypatch):
    from agentvault_registry.services import guild_self_dealing as SD
    from tests.test_guild_self_dealing_v0664 import ORDER, WORKER_OTHER, WORKER_SAME, _db
    db = _db()
    assert await SD.refusal(db, ORDER, worker_did=WORKER_SAME)
    assert not await SD.refusal(db, ORDER, worker_did=WORKER_OTHER)
    _force(monkeypatch, "unrelated")
    assert not await SD.refusal(db, ORDER, worker_did=WORKER_SAME), "the decision is the rule's"
    _force(monkeypatch, "same_developer")
    assert await SD.refusal(db, ORDER, worker_did=WORKER_OTHER)
    _force(monkeypatch, "same_organization")
    assert not await SD.refusal(db, ORDER, worker_did=WORKER_OTHER), "its own strictness: the same developer only"


def test_governed_codes_own_bounty_decides_by_the_rule(monkeypatch):
    from agentvault_registry.services import code_changes as cc
    from tests.test_code_changes_flow_v0663 import FakeStore
    s = FakeStore()
    s.agents["did:a:w"] = 7
    flow = cc.CodeChangeFlow(s)
    row, order = {"proposer_developer_id": 7}, {"worker_did": "did:a:w"}
    assert asyncio.run(flow._own_bounty(row, order)) is True
    _force(monkeypatch, "unrelated")
    assert asyncio.run(flow._own_bounty(row, order)) is False, "the decision is the rule's"
    _force(monkeypatch, "same_organization")
    assert asyncio.run(flow._own_bounty(row, order)) is False, "its own strictness: the same developer only"


def test_a_workflows_independent_of_decides_by_the_rule(monkeypatch):
    from agentvault_registry.services import workflow_rules as wr
    rules = {"independent_of": ["s1"]}
    assert wr.evaluate(rules, {"owner": 5, "owners_by_step": {"s1": 5}})
    assert not wr.evaluate(rules, {"owner": 5, "owners_by_step": {"s1": 6}})
    monkeypatch.setattr(rp, "relate_developers", lambda a, b: rp.Relation("unrelated", "unrelated:forced"))
    assert not wr.evaluate(rules, {"owner": 5, "owners_by_step": {"s1": 5}}), "the decision is the rule's"
    assert wr.evaluate(rules, {"owner": None, "owners_by_step": {"s1": 5}}), "its own strictness: an owner it cannot see fails"


def test_the_bonds_raters_read_the_rules_sql_twin():
    from agentvault_registry.services import reputation_bond as rb
    sql = " ".join(str(getattr(rb, name)) for name in dir(rb) if "rated_peers" in str(getattr(rb, name)))
    assert f"NOT {rp.SQL_RATER_SAME_DEVELOPER}" in sql, "the bond's raters must read the related-party rule's SQL twin"


def test_the_award_and_both_accepts_record_the_relation():
    """Read from the source: the Guild's award records it after its claim, and both contract accepts after theirs (the award itself runs
    on a real Postgres in test_related_party_v0677_db.py)."""
    import inspect
    from agentvault_registry.routers import contracts, contracts_v2, guild
    award = inspect.getsource(guild._award_bid)         # the award route's body (guild.award calls it)
    assert award.index("record_on_order(") > award.index("UPDATE guild_work_orders SET status='awarded'")
    v2 = inspect.getsource(contracts_v2.accept_as)
    assert v2.index("record_on_contract(") > v2.index("UPDATE contracts SET status='agreed'")
    v1 = inspect.getsource(contracts)
    assert v1.index("record_on_contract(") > v1.index("UPDATE contracts SET status='agreed'")
