"""V0689 89-OC: what a contract's card says in a chat: who has to act and on which part, the date that matters, what was paid and how
it ended. The turn and the ending are the contracts list's own (services/contract_views), so page, list and card say one thing."""
import datetime as dt
from decimal import Decimal

import pytest

from agentvault_registry.services import chat_live_cards as lc
from agentvault_registry.services.contract_live_card import contract_card, standing

NOW = dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc)
CLIENT, PROVIDER = "did:theprotocol:a:client", "did:theprotocol:b:provider"


def at(hours: float) -> dt.datetime:
    return NOW + dt.timedelta(hours=hours)


def contract(status: str, **more) -> dict:
    return {"id": "ctr_abc", "title": "Catalogue texts", "status": status, "client_did": CLIENT, "provider_did": PROVIDER,
            "total_amount": Decimal("240"), "currency": "SBXA", "deadline": at(96), "offer_expires_at": at(24),
            "escrow_ref": "esc_1" if status not in ("offered", "draft") else None, "origin_surface": "direct", **more}


def part(seq: int, status: str, amount: str = "80", due: float = None) -> dict:
    return {"seq": seq, "title": f"Part {seq}", "amount": Decimal(amount), "status": status, "due_at": at(due) if due else None}


def ev(kind: str, hours: float, actor: str = CLIENT, **payload) -> dict:
    return {"event_type": kind, "actor_did": actor, "payload": payload, "at": at(hours)}


PENDING = [part(1, "pending", due=24), part(2, "pending"), part(3, "pending")]


def said(c, parts=PENDING, events=()) -> dict:
    return standing(c, list(parts), [ev("offered", -72), *events])


def test_an_offer_waits_for_the_one_it_names_until_it_runs_out():
    s = said(contract("offered"))
    assert s["acts"] == {"did": PROVIDER, "what": "answer"} and s["deadline"] == at(24).isoformat()
    assert said(contract("offered", provider_did=None))["acts"] is None


def test_work_waits_for_the_provider_on_the_next_part_by_that_parts_date():
    s = said(contract("agreed"), PENDING, [ev("agreed", -48, PROVIDER)])
    assert s["acts"] == {"did": PROVIDER, "what": "hand_in", "part": 1} and s["deadline"] == at(24).isoformat()
    s = said(contract("in_progress"), [part(1, "released"), part(2, "pending"), part(3, "pending")])
    assert s["acts"]["part"] == 2 and s["deadline"] == at(96).isoformat()          # no date of its own: the contract's


def test_a_part_handed_in_waits_for_the_client():
    parts = [part(1, "released"), part(2, "submitted"), part(3, "pending")]
    s = said(contract("in_progress"), parts, [ev("milestone_submitted", -2, PROVIDER, seq=2)])
    assert s["acts"] == {"did": CLIENT, "what": "check", "part": 2} and s["deadline"] is None
    assert s["steps"]["submitted"] == at(-2).isoformat() and s["paid"] == "80"


def test_a_part_being_paid_waits_for_nobody():
    assert said(contract("in_progress"), [part(1, "releasing"), part(2, "pending")])["acts"] is None


def test_a_dispute_says_since_when_by_whom_and_what_is_paid():
    parts = [part(1, "released"), part(2, "rejected"), part(3, "pending")]
    s = said(contract("disputed"), parts, [ev("disputed", -3, CLIENT, seq=2)])
    assert s["acts"] is None and s["dispute"] == {"since": at(-3).isoformat(), "by": "client"} and s["paid"] == "80"
    assert said(contract("disputed"), parts, [ev("disputed", -3, PROVIDER)])["dispute"]["by"] == "provider"


def test_a_paid_contract_says_when_and_no_more():
    parts = [part(1, "released"), part(2, "released"), part(3, "released")]
    s = said(contract("completed"), parts, [ev("milestone_released", -1, seq=3)])
    assert s["ended"] == {"as": "paid", "at": at(-1).isoformat(), "to_worker": "240", "to_poster": None}
    assert s["acts"] is None and s["steps"]["paid"] == at(-1).isoformat()


@pytest.mark.parametrize("status,events,parts,ended", [
    ("cancelled", [ev("refused", -1, PROVIDER)], PENDING, ("refused", None, None)),
    ("cancelled", [ev("cancelled", -1, phase="offer")], PENDING, ("withdrawn", None, None)),
    ("expired", [ev("expired", -1, "reaper")], PENDING, ("expired", None, None)),
    ("cancelled", [ev("agreed", -5), ev("cancelled", -1)], [part(1, "released"), part(2, "pending"), part(3, "pending")],
     ("cancelled", "80", "160")),
    ("settled", [ev("disputed", -9), ev("resolved", -1, "admin")], [part(1, "released"), part(2, "rejected"), part(3, "pending")],
     ("decided", None, None)),
])
def test_an_ended_contract_says_how_and_what_went_where(status, events, parts, ended):
    escrow = "esc_1" if any(e["event_type"] in ("agreed", "disputed") for e in events) else None
    s = said(contract(status, escrow_ref=escrow), parts, events)
    assert (s["ended"]["as"], s["ended"]["to_worker"], s["ended"]["to_poster"]) == ended, s["ended"]


def test_the_card_carries_the_parts_and_passes_its_own_check():
    c = contract("in_progress")
    parts = [part(1, "released"), part(2, "submitted"), part(3, "pending")]
    stands = standing(c, parts, [ev("offered", -72), ev("agreed", -48, PROVIDER)])
    stands["acts"]["name"] = "Mara's Stall"
    card = contract_card(c, parts, stands, client_name="Mara's Stall", provider_name="Quill and Bench")
    assert card["type"] == "contract.live" and card["refs"] == {"contract_id": "ctr_abc"}
    d = card["data"]
    assert [p["status"] for p in d["parts"]] == ["released", "submitted", "pending"] and d["parts_total"] == 3
    assert (d["amount"], d["paid"], d["currency"]) == ("240", "80", "SBXA")
    assert d["client_name"] == "Mara's Stall" and d["acts"]["part"] == 2
    assert lc.validate_contract_live(d) is None


def test_a_contract_of_many_long_parts_still_fits_a_card():
    parts = [{"seq": i, "title": "t" * 200, "amount": Decimal("1"), "status": "pending", "due_at": at(i)} for i in range(1, 61)]
    c = contract("agreed", title="T" * 200)
    card = contract_card(c, parts, standing(c, parts, []), client_name="c" * 300, provider_name="p" * 300)
    from agentvault_registry.services.chat_service import CARD_MAX_BYTES
    import json
    assert len(json.dumps(card).encode()) <= CARD_MAX_BYTES and card["data"]["parts_total"] == 60
    assert lc.validate_contract_live(card["data"]) is None


@pytest.mark.parametrize("key,value", [
    ("contract_id", "gwo_1"), ("title", ""), ("status", "paid"), ("parts", "none"), ("parts", [{"seq": "1"}]),
    ("acts", {"did": CLIENT, "what": "pay"}), ("ended", {"as": "lost", "at": None, "to_worker": None, "to_poster": None}),
    ("paid", {"amount": 1}), ("parts_total", "3"),
])
def test_a_card_of_another_shape_is_refused(key, value):
    c = contract("agreed")
    data = contract_card(c, PENDING, standing(c, PENDING, []), client_name=None, provider_name=None)["data"]
    assert lc.validate_contract_live(data) is None
    assert lc.validate_contract_live({**data, key: value}), (key, value)
