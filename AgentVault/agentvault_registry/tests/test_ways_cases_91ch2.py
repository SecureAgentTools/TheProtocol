"""V0691 91-CH2: the case file that the routes and the pages both test against (console: services/work/ways.cases.json).

Each case holds the facts of a work and the read's fields that follow from them. `ways` is made by services/work_ways, so the
file cannot drift from the rule the routes ask; `python3 tests/test_ways_cases_91ch2.py --write` makes it anew. The values are
examples. That the routes' own reads have the same form in these states is asked by test_order_ways_91ch2_db.py and
test_contract_ways_91ch2_db.py with `shape` (DESIGN_91CH.md section 14.7).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import sys
import time
from pathlib import Path

import pytest

import agentvault_registry
from agentvault_registry.services import work_proposals
from agentvault_registry.services import work_ways as W

FILE = Path(agentvault_registry.__file__).parent / "static/new_registry_frontend/src/services/work/ways.cases.json"
NOTE = ("Made by agentvault_registry/tests/test_ways_cases_91ch2.py (--write). `read` holds the fields a page reads from a "
        "contract or an order; `facts` is what the registry's rule was asked. Amounts are text, times ISO with a zone.")
MADE, UNTIL = "2026-12-29T12:00:00+00:00", "2027-01-05T12:00:00+00:00"
DIGEST = "sha256:9f2c1b0e7d4a4c51b3f6a8e2d0c9b7a6f5e4d3c2b1a09f8e7d6c5b4a39281706"
TEST_FAILED = {"code": "test_failed"}


def order(status, *, part=None, delivery=None, **facts):
    return {"rail": "order", "status": status, "part_status": part or status, "held": "35", "delivery": delivery, **facts}


def contract(status, part, *, delivery=None, **facts):
    # two parts: the one at hand pays 25, a second of 10 was never begun
    return {"rail": "contract", "status": status, "part_status": part, "held": "35", "seq": 1, "amount": "25",
            "delivery": delivery, "later_parts": True, **facts}


def proposal(number, by, *, to_worker="25", to_payer="10", answer=None, stopped=False):
    one = {"number": number, "kind": "split", "by": by, "waits_for": "worker" if by == "payer" else "payer",
           "terms": {"to_worker": to_worker, "to_payer": to_payer}, "held": "35",
           "words": "Half of the second page is missing, the rest is good.", "digest": DIGEST, "made_at": MADE,
           "until": UNTIL, "answer": answer, "answered_at": "2026-12-30T09:00:00+00:00" if answer else None}
    if answer:
        one["waits_for"] = None
    if stopped:
        one["stopped"] = True
    return one


# name, facts, the read's other fields
CASES = [
    ("order in work", order("awarded", can_date=True), {}),
    ("contract in work", contract("in_progress", "pending"), {}),
    ("order handed in", order("submitted", delivery=1), {}),
    ("contract handed in", contract("in_progress", "submitted", delivery=1), {}),
    ("order test failed", order("submitted", delivery=1, test_failed=True), {"pay_refused": TEST_FAILED}),
    ("contract test failed", contract("in_progress", "submitted", delivery=1, test_failed=True), {"pay_refused": TEST_FAILED}),
    ("order changes asked", order("submitted", delivery=1), {}),
    ("order disputed by a rejection", order("disputed", part="submitted", delivery=1, disputed_by="payer"), {}),
    ("contract disputed by a rejection", contract("disputed", "rejected", delivery=1, disputed_by="payer"), {}),
    ("contract disputed by the clock, nothing handed in",
     contract("disputed", "pending", disputed_by="clock_deadline", date_passed=True), {}),
    ("order disputed by the clock, the poster stayed silent",
     order("disputed", part="submitted", delivery=1, disputed_by="clock_silence", date_passed=True), {}),
    ("contract disputed by the worker", contract("disputed", "submitted", delivery=1, disputed_by="worker"), {}),
    ("order disputed, the test failed", order("disputed", part="submitted", delivery=1, disputed_by="payer", test_failed=True),
     {"pay_refused": TEST_FAILED}),
    ("contract disputed, the date of the next part passed",
     contract("disputed", "rejected", delivery=2, disputed_by="payer", date_passed=True), {}),
    ("order handed in, the payer proposes a split", order("submitted", delivery=1), {"proposals": [proposal(1, "payer")]}),
    ("contract disputed, the worker proposes a split",
     contract("disputed", "rejected", delivery=1, disputed_by="payer"),
     {"proposals": [proposal(1, "payer", to_worker="10", to_payer="25", answer="replaced"), proposal(2, "worker")]}),
    ("order handed in, a split that waits while the payer is stopped",
     order("submitted", delivery=1, payer_stopped=True), {"proposals": [proposal(1, "payer", stopped=True)]}),
    ("contract handed in by a worker elsewhere whose registry takes no proposal",
     contract("in_progress", "submitted", delivery=1, elsewhere="worker", elsewhere_steps=["rounds"]), {}),
    ("order ended by both", order("settled", delivery=1), {"ended_as": "both", "proposals": [proposal(1, "payer", answer="signed")]}),
    ("contract ended by both", contract("completed", "released", delivery=1),
     {"ended_as": "both", "proposals": [proposal(1, "worker", answer="signed")]}),
    ("order given back", order("cancelled"), {"ended_as": "given_back"}),
    ("contract given back", contract("cancelled", "cancelled"), {"ended_as": "given_back"}),
]


def _ways(facts):
    return W.ways(W.Facts(**{**facts, "elsewhere_steps": tuple(facts.get("elsewhere_steps", ()))}))


def built():
    cases = []
    for name, facts, more in CASES:
        read = {"status": facts["status"], "proposals": [], "ways": _ways(facts), **more}
        cases.append({"name": name, "rail": facts["rail"], "facts": facts, "read": read})
    return {"note": NOTE, "cases": cases}


def shape(read):
    """What a route's read and a case must agree on, the values aside: the status, each side's ways with their fields, the
    proposals with theirs, how it ended and why a payment is refused."""
    return {"status": read["status"],
            "ways": {side: {name: sorted(fields) for name, fields in read["ways"][side].items()} for side in ("payer", "worker")},
            "proposals": [(p["by"], p["waits_for"], p["answer"], sorted(p)) for p in read["proposals"]],
            "ended_as": read.get("ended_as"), "pay_refused": (read.get("pay_refused") or {}).get("code")}


def the_case(name):
    return next(c["read"] for c in built()["cases"] if c["name"] == name)


def rendered():
    return json.dumps(built(), indent=2, ensure_ascii=False) + "\n"


def test_the_case_file_is_what_the_rule_makes():
    assert FILE.read_text(encoding="utf-8") == rendered(), "python3 tests/test_ways_cases_91ch2.py --write"


def test_every_case_has_its_own_name():
    names = [name for name, _, _ in CASES]
    assert len(set(names)) == len(names)


def got(name):
    return next(c["read"]["ways"] for c in built()["cases"] if c["name"] == name)


def test_no_side_takes_units_back_or_pays_without_the_rule():
    # work in hand: the payer has no act here that ends it, the worker may only give it back (an order) or propose
    assert got("order in work") == {"payer": {}, "worker": {"give_back": {"amount": "35"}, "propose": {"kinds": ["date"], "held": "35"}}}
    # 91-CH3: a later date is something to propose, a split is not: nothing was handed in
    assert not W.may_split(got("order in work")["worker"]) and W.may_split(got("order handed in")["worker"])
    # what waits is not given back: the payer answers it, or both split
    assert set(got("order handed in")["worker"]) == {"propose"} and set(got("order handed in")["payer"]) == {"propose"}
    # after a failed test nobody is offered to pay, in a dispute neither
    assert "pay" not in got("order disputed, the test failed")["payer"]


def test_who_the_dispute_protects_may_let_it_go():
    assert "let_go" in got("order disputed by a rejection")["payer"] and "let_go" not in got("order disputed by a rejection")["worker"]
    assert "let_go" in got("order disputed by the clock, the poster stayed silent")["worker"]
    assert "let_go" in got("contract disputed by the worker")["worker"]
    assert got("contract disputed by the clock, nothing handed in")["payer"]["let_go"] == {"needs_until": True}
    assert "pay" not in got("contract disputed by the clock, nothing handed in")["payer"]


def test_pay_names_the_part_and_asks_a_new_date_only_where_the_work_goes_on():
    assert got("contract disputed by a rejection")["payer"]["pay"] == {"seq": 1, "delivery": 1, "amount": "25", "needs_until": False}
    assert got("contract disputed, the date of the next part passed")["payer"]["pay"]["needs_until"] is True
    assert got("order disputed by a rejection")["payer"]["pay"] == {"delivery": 1, "amount": "35", "needs_until": False}


def test_an_ended_work_offers_nothing():
    for name in ("order ended by both", "contract ended by both", "order given back", "contract given back"):
        assert got(name) == {"payer": {}, "worker": {}}


def test_a_card_names_who_answers_a_proposal_that_waits():
    from agentvault_registry.services import contract_live_card, guild_live_card
    now = dt.datetime.now(dt.timezone.utc)

    def made(by, days=0, kind="proposed"):
        return {"event_type": kind, "at": (now - dt.timedelta(days=days)).isoformat(), "actor_did": "did:x", "payload": {"number": 1, "by": by}}
    order = {"status": "submitted", "poster_did": "did:p", "worker_did": "did:w"}
    part = {"seq": 1, "status": "submitted", "amount": "5", "due_at": None}
    contract = {"status": "in_progress", "client_did": "did:p", "provider_did": "did:w", "total_amount": "5"}

    def on_order(*events):
        return guild_live_card.standing(order, list(events), bids=1, now=now, lapse=3)["acts"]

    def on_contract(*events):
        return contract_live_card.standing(contract, [part], list(events))["acts"]
    for card in (on_order, on_contract):
        assert card(made("worker"))["what"] == "answer_proposal" and card(made("worker"))["did"] == "did:p"
        assert card(made("payer"))["did"] == "did:w"
        for gone in ((made("worker", days=8),), (made("worker"), made("worker", kind="proposal_declined")),
                     (made("worker"), made("worker", kind="proposal_taken_back"))):
            assert card(*gone)["what"] == "check"


def test_the_cards_of_the_new_turns_and_ends_pass_the_check_a_copy_makes():
    from agentvault_registry.services import chat_live_cards as cards
    from agentvault_registry.services import contract_live_card, guild_live_card
    now = dt.datetime.now(dt.timezone.utc)

    def step(kind, **said):
        return {"event_type": kind, "at": now.isoformat(), "actor_did": "did:w", "payload": said}
    order = {"poster_did": "did:p", "worker_did": "did:w", "bounty": "5"}
    for status, events, key, want in (
            ("submitted", [step("proposed", by="worker", number=1)], "acts", "answer_proposal"),
            ("settled", [step("settled", resolution="signed_split", worker="2", poster="3")], "ended", "both"),
            ("cancelled", [step("cancelled", given_back=True, refund="5")], "ended", "given_back")):
        stands = guild_live_card.standing({**order, "status": status}, events, bids=1, now=now, lapse=3)
        assert stands[key]["what" if key == "acts" else "as"] == want and cards.validate_standing(stands) is None, stands
    contract = {"id": "ctr_1", "title": "A page", "client_did": "did:p", "provider_did": "did:w", "total_amount": "5", "currency": "AVT",
                "escrow_ref": "e", "origin_surface": None}
    part = {"seq": 1, "title": "one", "status": "submitted", "amount": "5", "due_at": None}
    for status, events, key, want in (
            ("in_progress", [step("proposed", by="worker", number=1)], "acts", "answer_proposal"),
            ("completed", [step("split_signed", to_worker="2", to_payer="3")], "ended", "both"),
            ("cancelled", [step("cancelled", given_back=True, refunded="5")], "ended", "given_back")):
        c = {**contract, "status": status}
        stands = contract_live_card.standing(c, [part], events)
        card = contract_live_card.contract_card(c, [part], stands, client_name="P", provider_name="W")
        assert stands[key]["what" if key == "acts" else "as"] == want and cards.validate_contract_live(card["data"]) is None, (stands, card)
    assert stands["ended"]["to_poster"] == "5"


def test_the_copy_of_a_contract_tells_the_provider_each_thing_once(monkeypatch):
    from agentvault_registry.services import contract_xframe, step_notices
    heard = []
    monkeypatch.setattr(step_notices, "copy_event", lambda p, **kw: heard.append(kw["way"]))
    view = {"proposals": [{"number": 1, "by": "payer", "answer": "replaced"}, {"number": 2, "by": "worker", "answer": "declined"},
                          {"number": 3, "by": "payer", "answer": None}, {"number": 4, "by": "worker", "answer": "signed"}],
            "events": [{"seq": 9, "event_type": "let_go", "payload": {"by": "payer"}},
                       {"seq": 10, "event_type": "let_go", "payload": {"by": "worker"}}]}
    contract_xframe._notify_ways({"cid": "ctr_x", contract_xframe.AGREED: view}, "disputed")
    assert heard == [("C22", "declined2"), ("C21", "proposal3"), ("C23", "signed4"), ("C19", "letgo9")], heard
    heard.clear()
    contract_xframe._notify_ways({"cid": "ctr_x", contract_xframe.AGREED: view}, None)     # first sight: only what waits
    assert heard == [("C21", "proposal3")], heard


async def test_a_read_waits_for_silent_registries_only_so_long(monkeypatch):
    from agentvault_registry.services import work_steps
    monkeypatch.setattr(work_steps, "READ_WAIT", 0.5)
    monkeypatch.setattr(work_steps, "_STEPS_SAID", {})
    answers, asked = asyncio.Event(), []

    async def courier(db, home):
        asked.append(home)
        if "silent" in home:
            await answers.wait()
        work_steps._STEPS_SAID[home] = (time.time() + 600, ("ways",))
        return ("ways",)
    monkeypatch.setattr(work_steps, "home_steps", courier)
    homes = ["https://quick", "https://silent-1", "https://silent-2", "https://quick", None]
    started = time.monotonic()
    assert await work_steps.steps_for_read(homes) == {"https://quick": ("ways",)}
    assert time.monotonic() - started < 0.9     # once for all of them: two silent ones in turn would take 1 s
    assert await work_steps.steps_for_read(homes) == {"https://quick": ("ways",)}
    assert sorted(asked) == ["https://quick", "https://silent-1", "https://silent-2"]     # what is being asked is not asked twice
    answers.set()
    await asyncio.sleep(0.05)
    assert set(await work_steps.steps_for_read(homes)) == {"https://quick", "https://silent-1", "https://silent-2"}


def test_the_card_waits_for_the_payer_on_a_later_date_until_the_work_moves_on():
    now = dt.datetime.now(dt.timezone.utc)
    step = lambda event, **said: {"event_type": event, "at": now, "payload": said}
    asked = [step("proposed", by="worker", kind="date", number=1)]
    waits = work_proposals.waits_for
    assert waits(asked, now) == "payer" and waits(asked, now, only="date") == "payer" and waits(asked, now, only="split") is None
    assert waits(asked + [step("more_time", until="x")], now) == "payer"       # given by itself, it ends no proposal
    assert waits(asked + [step("more_time", until="x", proposal=1)], now) is None
    for moved_on in ("submitted", "milestone_submitted", "disputed"):
        assert waits(asked + [step(moved_on)], now) is None, moved_on
    split = [step("proposed", by="payer", number=2)]
    assert waits([step("submitted")] + split + [step("submitted")], now) == "worker" and waits(split, now, only="date") is None


@pytest.mark.parametrize("value,text", [("35", "35"), ("35.0000000000", "35"), ("0.50", "0.5"), ("1E-8", "0.00000001"), ("0", "0")])
def test_amounts_are_plain_text(value, text):
    assert W.amount_text(value) == text


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(rendered(), encoding="utf-8")
        print("wrote", FILE)
    else:
        raise SystemExit("usage: python3 tests/test_ways_cases_91ch2.py --write")
