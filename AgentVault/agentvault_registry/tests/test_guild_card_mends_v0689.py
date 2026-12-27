"""V0689 89-OC: a card may say less than the order's or the contract's page, but never something else. Where the first build said
something else after a step nobody drew: a payment that stopped, an end that was only claimed, a status set back without an event,
a card a restart lost, and the platform's own sender names."""
import ast
import asyncio
import contextlib
import datetime as dt
import pathlib
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

import agentvault_registry
from agentvault_registry import database, models
from agentvault_registry.background_tasks import contract_reaper, guild_order_reaper
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import contract_live_card as clc
from agentvault_registry.services import guild_live_card as glc
from tests._sqlite_db import sqlite_db

PACKAGE = pathlib.Path(agentvault_registry.__file__).parent
NOW = dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc)
POSTER, WORKER, ORG_AGENT = "did:theprotocol:a:poster", "did:theprotocol:b:worker", "did:theprotocol:a:org-agent"
CLIENT, PROVIDER = POSTER, WORKER


def run(coro):
    return asyncio.run(coro)


def at(hours: float) -> dt.datetime:
    return NOW + dt.timedelta(hours=hours)


def ev(kind: str, hours: float, actor: str = POSTER, **payload) -> dict:
    return {"event_type": kind, "actor_did": actor, "payload": payload or None, "at": at(hours)}


def order(status: str, **more) -> dict:
    return {"status": status, "poster_did": POSTER, "worker_did": WORKER, "deadline": None, "dispute_id": None, "bounty": "35", **more}


def said(o: dict, *events) -> dict:
    return glc.standing(o, [ev("posted", -48), ev("awarded", -20), *events], bids=0, now=NOW, lapse=7)


RETAINED = ev("xf_stage_retained", -5, "registry", stage_agent=POSTER, held_for="admin")


# ── every event asks for the card ────────────────────────────────────────

@pytest.mark.parametrize("kind", ["payout_held", "xf_stage_retained", "held_payout_ending", "held_ending_failed", "disputed",
                                  "refunded", "an_event_a_later_release_adds"])
def test_every_event_of_an_order_asks_for_its_card(monkeypatch, kind):
    asked = []

    def spawn(coro, *, what=""):
        asked.append(what)
        coro.close()

    monkeypatch.setattr(cs, "spawn", spawn)
    glc.refresh_soon("gwo_1", 5, kind)
    assert any("guild order gwo_1" in w for w in asked), (kind, asked)


# ── a stopped payment stays on hold until something ends it ──────────────

@pytest.mark.parametrize("name,status,events", [
    ("handed to the administrators", "disputed", [ev("disputed", -4, "reaper", stuck="settling", xreg=True)]),
    ("an attempt that moved nothing", "settling", [ev("held_ending_failed", -1)]),
    ("an attempt under way", "settling", [ev("held_payout_ending", -1)]),
    ("the units back in the escrow", "disputed", [ev("disputed", -4, "reaper", stuck="settling"),
                                                  ev("stage_returned", -1, "admin", to="escrow")]),
])
def test_the_hold_stands(name, status, events):
    s = said(order(status), ev("settling", -6), RETAINED, *events)
    assert s["hold"] == {"since": at(-5).isoformat(), "who": "admin"} and s["acts"] is None, (name, s["hold"])


@pytest.mark.parametrize("name,status,end", [
    ("paid", "settled", ev("settled", -1)),
    ("paid again is claimed", "settling", ev("settling", -1)),
    ("the units went back to the organization", "cancelled", ev("stage_returned", -1, to=POSTER)),
])
def test_the_hold_ends(name, status, end):
    assert said(order(status), ev("settling", -6), RETAINED, end)["hold"] is None, name


def test_an_organizations_agent_is_named_only_while_the_payment_is_under_way():
    held = ev("xf_stage_retained", -5, "registry", stage_agent=ORG_AGENT, held_for="admin")
    s = said(order("settling"), ev("settling", -6), held)
    assert s["hold"]["who"] == ORG_AGENT and s["acts"] == {"did": ORG_AGENT, "what": "approve"}
    s = said(order("disputed"), ev("settling", -6), held, ev("disputed", -1, "reaper", stuck="settling", xreg=True))
    assert s["hold"]["who"] == "admin" and s["acts"] is None


@pytest.mark.parametrize("note,why,held", [
    ({"reason": "deadline_missed"}, "deadline_missed", False),
    ({"reason": "submitted_timeout", "days": 14}, "poster_silent", False),
    ({"stuck": "resolving", "xreg": True}, "stuck_payout", True),
])
def test_the_registrys_own_dispute_says_why(note, why, held):
    s = said(order("disputed"), ev("disputed", -3, "reaper", **note))
    assert s["dispute"] == {"since": at(-3).isoformat(), "by": "registry", "why": why}
    assert bool(s["hold"]) is held


def test_an_order_that_ended_because_a_stopped_payment_went_back_has_that_date():
    s = said(order("cancelled"), ev("settling", -6), RETAINED, ev("stage_returned", -2, ORG_AGENT, to=POSTER))
    assert (s["ended"]["as"], s["ended"]["at"]) == ("cancelled", at(-2).isoformat())


# ── a contract's end has the date of what ended it ───────────────────────

def contract(status: str, **more) -> dict:
    return {"id": "ctr_1", "title": "Texts", "status": status, "client_did": CLIENT, "provider_did": PROVIDER,
            "total_amount": Decimal("160"), "currency": "SBXA", "deadline": at(96), "offer_expires_at": at(24),
            "escrow_ref": "esc_1", "origin_surface": "direct", **more}


def parts(*states) -> list:
    return [{"seq": i, "title": f"Part {i}", "amount": Decimal("80"), "status": s, "due_at": None} for i, s in enumerate(states, 1)]


def cev(kind: str, hours: float, **payload) -> dict:
    return {"event_type": kind, "actor_did": CLIENT, "payload": payload, "at": at(hours)}


@pytest.mark.parametrize("name,status,states,events,how,when", [
    ("claimed, one part", "cancelled", ("cancelled",), [cev("cancelling", -2)], "cancelled", -2),
    ("claimed after a release", "cancelled", ("released", "cancelled"),
     [cev("milestone_released", -30, seq=1), cev("cancelling", -2)], "cancelled", -2),
    ("claimed and ended", "cancelled", ("released", "cancelled"),
     [cev("milestone_released", -30, seq=1), cev("cancelling", -2), cev("cancelled", -1)], "cancelled", -1),
    ("a ruling claimed after a release", "completed", ("released", "cancelled"),
     [cev("milestone_released", -30, seq=1), cev("resolving", -3)], "decided", -3),
    ("paid", "completed", ("released", "released"),
     [cev("milestone_released", -30, seq=1), cev("milestone_released", -1, seq=2)], "paid", -1),
])
def test_an_ended_contract_says_when_it_ended(name, status, states, events, how, when):
    s = clc.standing(contract(status), parts(*states), [cev("offered", -72), cev("agreed", -48), *events])
    assert (s["ended"]["as"], s["ended"]["at"]) == (how, at(when).isoformat()), name


def test_an_offer_that_is_open_again_does_not_say_accepted():
    s = clc.standing(contract("offered", escrow_ref=None), parts("pending"),
                     [cev("offered", -72), cev("agreed", -48), cev("escrow_reverted", -1)])
    assert set(s["steps"]) == {"offered"}


# ── a status set back without an event ───────────────────────────────────

def test_a_payment_sent_back_to_the_escrow_asks_for_the_card_at_both_sites():
    tree = ast.parse((PACKAGE / "routers" / "guild.py").read_text(encoding="utf-8"))
    for name in ("_verify", "_dispute_payout"):
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
        asks = [n for n in ast.walk(fn) if isinstance(n, ast.If) and getattr(n.test, "id", "") == "compensated"
                and "look_again(oid)" in ast.unparse(n)]
        assert asks, f"{name}: the status goes back without an event, and the card is not asked for"


# ── a card a restart lost ────────────────────────────────────────────────

@pytest.fixture()
def cards(monkeypatch):
    db = sqlite_db(models.Developer, models.Agent, models.Contract)
    db.sync.execute(text("CREATE TABLE guild_work_orders (id TEXT PRIMARY KEY, announce_message_id TEXT)"))
    db.sync.execute(text("CREATE TABLE guild_order_events (order_id TEXT, created_at TIMESTAMP)"))
    db.sync.execute(text("CREATE TABLE contract_events (contract_id TEXT, created_at TIMESTAMP)"))
    fresh, stale = dt.datetime.now(dt.timezone.utc), dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)
    for oid, mid, when in (("gwo_new", "m1", fresh), ("gwo_old", "m2", stale), ("gwo_no_card", None, fresh)):
        db.sync.execute(text("INSERT INTO guild_work_orders (id, announce_message_id) VALUES (:i, :m)"), {"i": oid, "m": mid})
        db.sync.execute(text("INSERT INTO guild_order_events VALUES (:i, :t)"), {"i": oid, "t": when})
    for cid, mid, when in (("ctr_new", "m3", fresh), ("ctr_old", "m4", stale), ("ctr_no_card", None, fresh)):
        db.add(models.Contract(id=cid, client_did=CLIENT, provider_did=PROVIDER, title="t", total_amount=Decimal("1"),
                               currency="SBXA", status="agreed", announce_message_id=mid))
        db.sync.execute(text("INSERT INTO contract_events VALUES (:i, :t)"), {"i": cid, "t": when})
    db.sync.commit()

    @contextlib.asynccontextmanager
    async def ctx():
        yield db

    monkeypatch.setattr(database, "get_db_context", ctx)
    looked = []

    async def refresh(oid, seq):
        looked.append(oid)

    monkeypatch.setattr(glc, "refresh", refresh)
    monkeypatch.setattr(clc, "refresh", refresh)
    return looked


@pytest.mark.parametrize("module,new,old", [(glc, "gwo_new", "gwo_old"), (clc, "ctr_new", "ctr_old")], ids=["orders", "contracts"])
def test_a_missed_card_is_asked_for_again(cards, module, new, old):
    assert run(module.mend_missed(5)) == 1 and cards == [new], cards
    cards.clear()
    assert run(module.mend_missed(24 * 60)) == 2 and sorted(cards) == sorted([new, old]), cards


@pytest.mark.parametrize("reaper,module", [(guild_order_reaper, glc), (contract_reaper, clc)], ids=["orders", "contracts"])
def test_a_reaper_looks_back_a_day_after_a_start_and_five_minutes_after(monkeypatch, reaper, module):
    asked, answers = [], iter([-1, 3, 0])

    async def mend_missed(minutes):
        asked.append(minutes)
        return next(answers)

    monkeypatch.setattr(module, "mend_missed", mend_missed)

    async def go():
        since = reaper._CARDS_SINCE_FIRST
        for _ in range(3):
            since = await reaper._mend_cards(since)

    run(go())
    assert asked == [24 * 60, 24 * 60, 5], asked          # a round that could not read asks the same window again
    source = (PACKAGE / "background_tasks" / f"{reaper.__name__.rsplit('.', 1)[-1]}.py").read_text(encoding="utf-8")
    assert "cards_since = await _mend_cards(cards_since)" in source, "the reaper's own round asks"


# ── a step line says "to act" only where there is something to do ────────

def test_a_step_line_names_without_asking_when_nothing_is_to_be_done():
    assert glc.step_line("Fix", "paid", "gwo_1", "worker", False) == "Fix: paid. @worker. (gwo_1)"
    assert glc.step_line("Fix", "awarded", "gwo_1", "worker") == "Fix: awarded. @worker to act. (gwo_1)"
