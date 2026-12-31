"""V0689 89-OC: one card for every line of the design's two state tables, made by the registry's own functions and written to the file
the console's test reads (services/chat/liveCards.generated.json): the page is tested on what this registry writes, not on keys a
test made up. `UPDATE_LIVE_CARDS=1 pytest tests/test_live_cards_cases_v0689.py` writes the file."""
import datetime as dt
import json
import os
import pathlib
from decimal import Decimal

import agentvault_registry
from agentvault_registry.services import chat_live_cards as lc
from agentvault_registry.services import contract_live_card as clc
from agentvault_registry.services import guild_live_card as glc

FILE = (pathlib.Path(agentvault_registry.__file__).parent / "static" / "new_registry_frontend" / "src" / "services" / "chat"
        / "liveCards.generated.json")

NOW = dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc)
MARA, TEXTS = "did:theprotocol:a:maras-stall", "did:theprotocol:b:harbor-texts"
HARBOR, QUILL = "did:theprotocol:a:harbor-house", "did:theprotocol:b:quill-and-bench"
NAMES = {MARA: "Mara's Stall", TEXTS: "Harbor Texts", HARBOR: "Harbor House", QUILL: "Quill and Bench"}


def at(hours: float) -> str:
    return (NOW + dt.timedelta(hours=hours)).isoformat()


# ── orders ───────────────────────────────────────────────────────────────

def _ev(n: int, kind: str, hours: float, actor: str = MARA, **payload) -> dict:
    return {"seq": n, "event_type": kind, "actor_did": actor, "payload": payload or None, "at": at(hours)}


def _order(status: str, events=(), *, bids: int = 0, waits: bool = False, **more) -> dict:
    o = {"id": "gwo_case", "poster_did": MARA, "title": "Proofread the catalogue", "bounty": Decimal("35"), "currency": "SBXA",
         "status": status, "worker_did": None, "model_usage": None, "acceptance_kind": None, "acceptance_state": None,
         "deadline": None, "dispute_id": None, "cross_root": None, **more}
    record = [_ev(1, "posted", -48)] + [{**e, "seq": i} for i, e in enumerate(events, start=2)]
    return glc.compose(o, record, bids=bids, names=NAMES, now=NOW, lapse=7, waits=waits)


def _taken(*more, deadline: float = 30, status: str = "awarded", **extra) -> dict:
    """An order Harbor Texts was awarded, with what happened after."""
    return _order(status, [_ev(0, "awarded", -20), *more], worker_did=TEXTS, deadline=at(deadline), **extra)


def order_cases() -> dict:
    handed = _ev(0, "submitted", -2, TEXTS)
    settling = _ev(0, "settling", -1)
    stopped = _ev(0, "xf_stage_retained", -0.5, "registry", stage_agent=MARA, held_for="admin", amount="35")
    return {
        "open_no_bid": _order("open", deadline=at(30)),
        "open_bids": _order("open", [_ev(0, "bid", -5, TEXTS)], bids=3, deadline=at(30)),
        "awarded": _taken(),
        "awarded_late": _taken(deadline=-5),
        "submitted": _taken(handed, status="submitted"),
        "settling": _taken(handed, settling, status="settling"),
        "stopped_admin": _taken(handed, settling, stopped, status="settling"),
        "stopped_yes": _order("settling", [_ev(0, "awarded", -20), handed, settling,
                                           {**stopped, "payload": {"stage_agent": HARBOR, "held_for": "admin"}}],
                              worker_did=TEXTS, poster_did=MARA),
        "stopped_handed_over": _taken(handed, settling, stopped, _ev(0, "disputed", -0.2, "reaper", stuck="settling", xreg=True),
                                      status="disputed"),
        "stopped_back_in_escrow": _taken(handed, settling, stopped, _ev(0, "disputed", -0.3, "reaper", stuck="settling"),
                                         _ev(0, "held_payout_ending", -0.2, "admin"),
                                         _ev(0, "stage_returned", -0.1, "admin", to="escrow"), status="disputed"),
        "waits_for_admin": _taken(handed, status="submitted", cross_root="root-b", waits=True),
        "disputed": _taken(handed, _ev(0, "disputed", -1), status="disputed"),
        "disputed_by_worker": _taken(handed, _ev(0, "disputed", -1, TEXTS), status="disputed"),
        "disputed_deadline": _taken(_ev(0, "disputed", -1, "reaper", reason="deadline_missed"), status="disputed", deadline=-200),
        "disputed_poster_silent": _taken(handed, _ev(0, "disputed", -1, "reaper", reason="submitted_timeout", days=14),
                                         status="disputed"),
        "resolved": _taken(handed, _ev(0, "disputed", -3), _ev(0, "resolved", -1, "admin"), status="resolved",
                           resolved_worker_amt=Decimal("25"), resolved_poster_amt=Decimal("10")),
        "settled": _taken(handed, settling, _ev(0, "settled", -1), status="settled"),
        "settled_after_ruling": _taken(handed, _ev(0, "disputed", -4), _ev(0, "resolving", -2, "admin"),
                                       _ev(0, "settled", -1, "admin", resolution="split", worker="25", poster="10"), status="settled"),
        "cancelled": _order("cancelled", [_ev(0, "cancelled", -1)]),
        "cancelled_after_a_stopped_payment": _taken(handed, settling, stopped, _ev(0, "held_payout_ending", -0.3, HARBOR),
                                                    _ev(0, "stage_returned", -0.1, HARBOR, to=MARA), status="cancelled"),
        "expired": _order("expired", [_ev(0, "expired", -1, "reaper")]),
        "lapsed": _taken(_ev(0, "cancelled", -1, "reaper", via="reaper_lapse"), status="cancelled", deadline=-200),
        # V0691 91-CH2: a proposal that waits, and the two new ways an order ends
        "proposal_waits": _taken(handed, _ev(0, "proposed", -1, TEXTS, number=1, by="worker"), status="submitted"),
        "proposal_waits_in_dispute": _taken(handed, _ev(0, "disputed", -2), _ev(0, "proposed", -1, number=1, by="payer"),
                                            status="disputed"),
        "signed_split": _taken(handed, _ev(0, "proposed", -3, number=1, by="payer"), _ev(0, "split_signed", -2, TEXTS),
                               _ev(0, "settled", -1, TEXTS, resolution="signed_split", worker="25", poster="10"), status="settled"),
        "given_back": _taken(_ev(0, "cancelled", -1, TEXTS, via="given_back", given_back=True, refund="35"), status="cancelled"),
    }


# ── contracts ────────────────────────────────────────────────────────────

def _part(seq: int, status: str, title: str, *, due: float = None, on_hold: bool = False) -> dict:
    return {"seq": seq, "title": title, "amount": Decimal("80"), "status": status, "due_at": at(due) if due is not None else None,
            "on_hold": on_hold}


THREE = (("The table", 24), ("The calculator", None), ("The notes", None))


def _parts(*states: str, due: float = None) -> list:
    return [_part(i, state, title, due=(due if due is not None else when) if i == 1 else None)
            for i, (state, (title, when)) in enumerate(zip(states, THREE), start=1)]


def _contract(status: str, parts: list, events=(), **more) -> dict:
    c = {"id": "ctr_case", "title": "Calculator", "status": status, "client_did": MARA, "provider_did": QUILL,
         "total_amount": Decimal(80 * len(parts)), "currency": "SBXA", "deadline": at(96), "offer_expires_at": at(24),
         "escrow_ref": None if status in ("offered", "expired") else "esc_1", "origin_surface": "direct", **more}
    record = [_ev(1, "offered", -72)] + [{**e, "seq": i} for i, e in enumerate(events, start=2)]
    return clc.contract_card(c, parts, clc.standing(c, parts, record), client_name=NAMES[MARA],
                             provider_name=NAMES.get(c["provider_did"]))


def contract_cases() -> dict:
    fresh = _parts("pending", "pending", "pending")
    taken = _ev(0, "agreed", -48, QUILL)
    one_paid = [_ev(0, "milestone_submitted", -30, QUILL, seq=1), _ev(0, "milestone_released", -28, seq=1)]
    long = [_part(i, "released" if i < 23 else "pending", f"Chapter {i}") for i in range(1, 31)]
    held = [_part(1, "releasing", "The table", on_hold=True), _part(2, "pending", "The calculator"), _part(3, "pending", "The notes")]
    return {
        "offered": _contract("offered", fresh),
        "open_offer": _contract("offered", fresh, provider_did=None),
        "offered_again": _contract("offered", fresh, [taken, _ev(0, "escrow_reverted", -1, "reaper")]),
        "in_work": _contract("agreed", fresh, [taken]),
        "in_work_no_date": _contract("agreed", [_part(i, "pending", title) for i, (title, _due) in enumerate(THREE, start=1)],
                                     [taken], deadline=None),
        "in_work_one_part": _contract("agreed", [_part(1, "pending", "The table", due=24)], [taken]),
        "one_part_no_date": _contract("agreed", [_part(1, "pending", "The table")], [taken], deadline=None),
        "handed_in": _contract("in_progress", _parts("released", "submitted", "pending"),
                               [taken, *one_paid, _ev(0, "milestone_submitted", -2, QUILL, seq=2)]),
        "late": _contract("agreed", _parts("pending", "pending", "pending", due=-5), [taken]),
        "setting_aside": _contract("agreed", fresh, [taken], escrow_ref=None),
        "deposit_held": _contract("agreed", fresh, [taken, _ev(0, "escrow_held", -1, "reaper", held_for="admin")], escrow_ref=None),
        "part_on_hold": _contract("in_progress", held, [taken, _ev(0, "release_held", -2, "registry", seq=1, held_for="admin")]),
        "in_dispute": _contract("disputed", _parts("released", "rejected", "pending"),
                                [taken, *one_paid, _ev(0, "disputed", -3, MARA, seq=2)]),
        "paid": _contract("completed", _parts("released", "released", "released"),
                          [taken, *one_paid, _ev(0, "milestone_released", -1, seq=3)]),
        "decided": _contract("cancelled", _parts("released", "cancelled", "cancelled"),
                             [taken, *one_paid, _ev(0, "disputed", -5), _ev(0, "resolving", -2, "admin")]),
        "refused": _contract("cancelled", fresh, [_ev(0, "refused", -1, QUILL)], escrow_ref=None),
        "cancelled_split": _contract("cancelled", _parts("released", "cancelled", "cancelled"),
                                     [taken, *one_paid, _ev(0, "cancelling", -2), _ev(0, "cancelled", -1)]),
        "cancelled_back": _contract("cancelled", fresh, [taken, _ev(0, "cancelling", -2)]),
        "withdrawn": _contract("cancelled", fresh, [_ev(0, "cancelled", -1, phase="offer")], escrow_ref=None),
        "expired": _contract("expired", fresh, [_ev(0, "expired", -1, "reaper")]),
        "long_contract": _contract("in_progress", long, [taken]),
        # V0691 91-CH2: a proposal that waits, a split both signed, and work given back with and without a part already paid
        "proposal_waits": _contract("agreed", fresh, [taken, _ev(0, "proposed", -1, number=1, by="payer")]),
        "signed_split": _contract("completed", _parts("released", "cancelled", "cancelled"),
                                  [taken, *one_paid, _ev(0, "proposed", -3, number=1, by="payer"), _ev(0, "resolving", -2, QUILL),
                                   _ev(0, "split_signed", -1, QUILL, number=1, to_worker="120", to_payer="40")]),
        "given_back": _contract("cancelled", fresh, [taken, _ev(0, "cancelled", -1, QUILL, given_back=True)]),
        "given_back_split": _contract("cancelled", _parts("released", "cancelled", "cancelled"),
                                      [taken, *one_paid, _ev(0, "cancelled", -1, QUILL, given_back=True)]),
    }


def cases() -> dict:
    return {"now": NOW.isoformat(), "order": order_cases(), "contract": contract_cases()}


def test_the_file_the_page_is_tested_on_is_what_the_registry_writes_today():
    made = json.dumps(cases(), indent=1, ensure_ascii=False, sort_keys=True) + "\n"
    if os.environ.get("UPDATE_LIVE_CARDS"):
        FILE.write_text(made, encoding="utf-8")
    assert FILE.read_text(encoding="utf-8") == made, "write it: UPDATE_LIVE_CARDS=1 pytest tests/test_live_cards_cases_v0689.py"


def test_every_one_of_them_passes_the_check_a_copy_makes():
    for kind, made in (("order", order_cases()), ("contract", contract_cases())):
        check = lc.validate_guild_live if kind == "order" else lc.validate_contract_live
        for name, card in made.items():
            assert check(card["data"]) is None, f"{kind} {name}: {check(card['data'])}"
            assert len(json.dumps(card).encode("utf-8")) < 8192, name
