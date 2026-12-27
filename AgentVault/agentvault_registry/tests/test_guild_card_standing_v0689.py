"""V0689 89-OC: where an order stands, for everybody who reads its card: who has to act, the date that matters, what holds it and how
it ended. One pure function says it (services/guild_live_card.standing); the card, and nothing else, reads it."""
import datetime as dt

import pytest

from agentvault_registry.services import chat_live_cards as lc
from agentvault_registry.services.guild_live_card import standing

NOW = dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc)
POSTER, WORKER, AGENT = "did:theprotocol:a:poster", "did:theprotocol:b:worker", "did:theprotocol:a:org-agent"


def at(hours: float) -> dt.datetime:
    return NOW + dt.timedelta(hours=hours)


def ev(kind: str, hours: float, actor: str = POSTER, **payload) -> dict:
    return {"event_type": kind, "actor_did": actor, "payload": payload or None, "at": at(hours)}


def order(status: str, **more) -> dict:
    return {"status": status, "poster_did": POSTER, "worker_did": None, "deadline": None, "dispute_id": None, "bounty": "35", **more}


def said(o: dict, events=(), bids: int = 0) -> dict:
    return standing(o, [ev("posted", -48), *events], bids=bids, now=NOW, lapse=7)


def test_an_open_order_without_a_bid_waits_for_nobody():
    s = said(order("open", deadline=at(30)))
    assert s["acts"] is None and s["deadline"] == at(30).isoformat() and s["back_at"] is None and s["ended"] is None
    assert s["steps"] == {"posted": at(-48).isoformat()}


def test_with_bids_the_poster_chooses():
    s = said(order("open", deadline=at(30)), [ev("bid", -5, WORKER)], bids=3)
    assert s["acts"] == {"did": POSTER, "what": "choose"}


def test_an_awarded_order_waits_for_its_worker_and_says_when_the_units_go_back():
    s = said(order("awarded", worker_did=WORKER, deadline=at(-5)), [ev("awarded", -20)])
    assert s["acts"] == {"did": WORKER, "what": "hand_in"}
    assert s["deadline"] == at(-5).isoformat() and s["back_at"] == (at(-5) + dt.timedelta(days=7)).isoformat()
    assert s["steps"]["awarded"] == at(-20).isoformat()


def test_an_order_with_a_dispute_filed_never_goes_back_by_itself():
    s = said(order("awarded", worker_did=WORKER, deadline=at(-5), dispute_id="7"))
    assert s["back_at"] is None


def test_handed_in_work_waits_for_the_poster():
    s = said(order("submitted", worker_did=WORKER, deadline=at(5)), [ev("awarded", -20), ev("submitted", -2, WORKER)])
    assert s["acts"] == {"did": POSTER, "what": "check"}
    assert s["deadline"] is None and s["steps"]["submitted"] == at(-2).isoformat()


@pytest.mark.parametrize("status", ["submitted", "open", "awarded"])
def test_an_organizations_order_names_the_agent_that_posted_it_for_the_organization(status):
    events = [ev("posted", -48, AGENT)]
    s = standing(order(status, worker_did=WORKER), events, bids=1, now=NOW, lapse=7)
    expected = WORKER if status == "awarded" else AGENT
    assert s["acts"]["did"] == expected


def test_a_payment_on_its_way_waits_for_nobody_and_is_not_on_hold():
    s = said(order("settling", worker_did=WORKER), [ev("settling", -1)])
    assert s["acts"] is None and s["hold"] is None
    s = said(order("resolving", worker_did=WORKER), [ev("resolving", -1), ev("payout_failed", -0.5)])
    assert s["hold"] is None   # the registry tries again by itself


@pytest.mark.parametrize("stopped", ["payout_held", "xf_stage_retained"])
def test_a_payment_that_stopped_is_on_hold_for_an_administrator(stopped):
    s = said(order("settling", worker_did=WORKER), [ev("settling", -2), ev(stopped, -1, held_for="admin", stage_agent=POSTER)])
    assert s["hold"] == {"since": at(-1).isoformat(), "who": "admin"} and s["acts"] is None


def test_an_organizations_held_payment_waits_for_the_agent_that_holds_it():
    held = ev("xf_stage_retained", -1, AGENT, held_for="admin", stage_agent=AGENT)
    s = standing(order("settling", worker_did=WORKER), [ev("posted", -48, AGENT), ev("settling", -2, AGENT), held],
                 bids=1, now=NOW, lapse=7)
    assert s["hold"] == {"since": at(-1).isoformat(), "who": AGENT}
    assert s["acts"] == {"did": AGENT, "what": "approve"}


def test_a_hold_that_was_ended_holds_nothing():
    s = said(order("settled", worker_did=WORKER),
             [ev("settling", -5), ev("xf_stage_retained", -4, held_for="admin", stage_agent=POSTER), ev("held_payout_ending", -3),
              ev("settled", -2)])
    assert s["hold"] is None


def test_a_dispute_says_since_when_and_who_opened_it():
    s = said(order("disputed", worker_did=WORKER), [ev("disputed", -3, POSTER)])
    assert s["acts"] is None and s["dispute"] == {"since": at(-3).isoformat(), "by": "poster"}
    s = said(order("disputed", worker_did=WORKER), [ev("disputed", -3, "reaper")])
    assert s["dispute"]["by"] == "registry"
    s = said(order("resolving", worker_did=WORKER), [ev("disputed", -3, WORKER), ev("resolving", -1)])
    assert s["dispute"] == {"since": at(-3).isoformat(), "by": "worker"}


def test_a_ruled_order_of_two_registries_waits_for_the_one_who_pays_out():
    s = said(order("resolved", worker_did=WORKER), [ev("disputed", -9), ev("verified", -1)])
    assert s["acts"] == {"did": POSTER, "what": "pay_out"}
    assert s["decision"] is None
    ruled = said(order("resolved", worker_did=WORKER, resolved_worker_amt="25", resolved_poster_amt="10"), [ev("disputed", -9)])
    assert ruled["decision"] == {"to_worker": "25", "to_poster": "10"}


def test_a_paid_order_says_when_it_was_paid_and_nothing_else():
    s = said(order("settled", worker_did=WORKER), [ev("settled", -1, payout="34", fee="1", payee=WORKER)])
    assert s["acts"] is None and s["ended"] == {"as": "paid", "at": at(-1).isoformat(), "to_worker": "34", "to_poster": None}
    assert s["steps"]["paid"] == at(-1).isoformat()


def test_a_ruled_and_paid_order_says_what_each_side_got():
    s = said(order("settled", worker_did=WORKER), [ev("disputed", -9), ev("settled", -1, resolution="split", worker="25", poster="10")])
    assert s["ended"] == {"as": "decided", "at": at(-1).isoformat(), "to_worker": "25", "to_poster": "10"}


@pytest.mark.parametrize("via,ended_as", [("reaper_lapse", "lapsed"), ("poster", "cancelled")])
def test_a_given_back_order_says_how_and_what_went_back(via, ended_as):
    s = said(order("cancelled"), [ev("cancelled", -1, "reaper", refund="35", via=via)])
    assert s["ended"] == {"as": ended_as, "at": at(-1).isoformat(), "to_worker": None, "to_poster": "35"}


def test_an_order_nobody_took_in_time():
    s = said(order("expired"), [ev("expired", -1, "reaper", auto_refund=True)])
    assert s["ended"] == {"as": "expired", "at": at(-1).isoformat(), "to_worker": None, "to_poster": "35"}


def test_times_read_as_text_are_taken_too():
    o = order("awarded", worker_did=WORKER, deadline="2026-12-27T10:00:00+00:00")
    s = standing(o, [{"event_type": "posted", "actor_did": POSTER, "payload": '{"x": 1}', "at": "2026-12-25T10:00:00+00:00"}],
                 bids=0, now=NOW, lapse=7)
    assert s["back_at"] == "2027-01-03T10:00:00+00:00" and s["steps"]["posted"] == "2026-12-25T10:00:00+00:00"


# the card carries it, and the card's own check (a copy takes a card only through it) takes what is written and nothing else


def _card(stands: dict) -> dict:
    return lc.guild_order_card({"id": "gwo_1", "title": "Proofread", "status": "awarded", "bounty": "35", "currency": "SBXA"}, [],
                               bid_count=1, stands=stands)


def test_the_card_carries_what_stands_and_leaves_out_what_says_nothing():
    stands = said(order("awarded", worker_did=WORKER, deadline=at(5)), [ev("awarded", -2)])
    stands["acts"]["name"] = "Harbor Texts"
    card = _card(stands)
    assert card["data"]["acts"] == {"did": WORKER, "what": "hand_in", "name": "Harbor Texts"}
    assert card["data"]["deadline"] == at(5).isoformat() and card["data"]["steps"]["awarded"] == at(-2).isoformat()
    assert not {"hold", "dispute", "ended"} & set(card["data"])
    assert lc.validate_guild_live(card["data"]) is None


@pytest.mark.parametrize("o,events", [
    (order("open"), [ev("bid", -1, WORKER)]),
    (order("settling", worker_did=WORKER), [ev("xf_stage_retained", -1, stage_agent=POSTER)]),
    (order("disputed", worker_did=WORKER), [ev("disputed", -1)]),
    (order("settled", worker_did=WORKER), [ev("settled", -1, resolution="split", worker="25", poster="10")]),
    (order("cancelled"), [ev("cancelled", -1, via="reaper_lapse", refund="35")]),
])
def test_every_standing_passes_the_cards_own_check(o, events):
    assert lc.validate_guild_live(_card(said(o, events, bids=1))["data"]) is None


@pytest.mark.parametrize("key,value", [
    ("acts", {"did": WORKER, "what": "take the units"}), ("acts", {"did": WORKER}), ("acts", {"did": WORKER, "what": "check", "link": "x"}),
    ("acts", "everybody"), ("acts", {"did": "d" * 201, "what": "check"}), ("hold", {"who": "admin"}),
    ("dispute", {"since": "now", "by": {"id": 1}}), ("ended", {"as": "vanished", "at": "x", "to_worker": None, "to_poster": None}),
    ("deadline", {"at": 1}), ("back_at", "x" * 41), ("steps", {"posted": "x", "stolen": "y"}), ("steps", ["x"]),
])
def test_a_part_of_another_shape_is_refused(key, value):
    data = _card(said(order("open")))["data"]
    assert lc.validate_guild_live(data) is None
    assert lc.validate_guild_live({**data, key: value}), (key, value)
