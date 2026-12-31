"""91-QR: a registry that does not answer is waited for. One rule says what silence is (services/silence), and the return of an
exchange route follows it: a silent try does not count toward the eight, the gaps grow with the age of the return, a silent
registry is asked once in a pass, an answer or a call from it ends the wait, and after 14 days a person decides.

The lines of a room are tested in test_silent_registry_91qr_db.py."""
from __future__ import annotations

import asyncio
import datetime as dt
from types import SimpleNamespace

import pytest

from agentvault_registry.services import silence
from tests._doubles import letters_at_their_turn
from tests.test_fx_dead_letter_refund_whole import _no_rows
from tests.test_fx_unknown_outcomes import ROUTER, _DB, _row

NOW = dt.datetime.now(dt.timezone.utc)
GW = "https://gateway.example"
SILENT_LEG = "2pc leg 400: Target TEG rejected transfer (no answer from the target ledger)"


class Store:
    """The shared store, as silence uses it."""

    def __init__(self):
        self.h, self.v = {}, {}

    async def hsetnx(self, key, field, value):
        self.h.setdefault(key, {}).setdefault(field, value)

    async def hdel(self, key, field):
        return 1 if self.h.get(key, {}).pop(field, None) is not None else 0

    async def hgetall(self, key):
        return dict(self.h.get(key, {}))

    async def set(self, key, value, ex=None):
        self.v[key] = value

    async def get(self, key):
        return self.v.get(key)


@pytest.fixture()
def store(monkeypatch):
    kept = Store()

    async def _store():
        return kept
    monkeypatch.setattr(silence, "_store", _store)
    monkeypatch.delenv("CHAT_FEDERATION_SILENCE_DAYS", raising=False)
    return kept


# ── the rule ────────────────────────────────────────────────────────

@pytest.mark.parametrize("status,silent", [
    (None, True), (408, True), (425, True), (429, True), (502, True), (503, True), (504, True),
    (200, False), (400, False), (401, False), (403, False), (404, False), (409, False), (423, False), (500, False), (501, False)])
def test_what_silence_is(status, silent):
    assert silence.is_silence(status) is silent


@pytest.mark.parametrize("detail,silent", [
    ("no answer: ConnectError: refused", True), ("no answer: ReadTimeout: ", True), ("HTTP 503: <html>", True),
    ("HTTP 429: slow down", True), ("HTTP 403: {}", False), ("HTTP 500: {}", False), ("HTTP 200", False),
    ("this peer is quarantined", False), ("", False), (None, False)])
def test_a_written_down_failure_says_whether_it_was_silence(detail, silent):
    assert silence.silent_detail(detail) is silent


def test_the_gap_is_half_the_age_from_a_second_to_an_hour():
    assert [silence.gap_s(a) for a in (0, 1, 2, 60, 600, 7200, 7201, 10 ** 7)] == [1.0, 1.0, 1.0, 30.0, 300.0, 3600.0, 3600.0, 3600.0]


@pytest.mark.parametrize("set_to,days", [(None, 14.0), ("", 14.0), ("3", 3.0), ("0", 14.0), ("-1", 14.0), ("many", 14.0)])
def test_how_long_a_silent_registry_is_waited_for(monkeypatch, set_to, days):
    monkeypatch.delenv("CHAT_FEDERATION_SILENCE_DAYS", raising=False)
    if set_to is not None:
        monkeypatch.setenv("CHAT_FEDERATION_SILENCE_DAYS", set_to)
    assert silence.days() == days


def test_silent_since_the_first_try_without_an_answer_until_an_answer(store):
    async def _go():
        assert await silence.heard(GW) is False, "it was not silent"
        assert await silence.woke_at(GW) == 0.0
        await silence.heard_nothing(GW)
        first = (await silence.silent_since())[GW]
        await silence.heard_nothing(GW)
        assert (await silence.silent_since())[GW] == first, "since the first one"
        assert await silence.long_silent() == {}
        store.h[silence.SINCE_KEY][GW] = (NOW - dt.timedelta(hours=7)).isoformat()
        assert list(await silence.long_silent()) == [GW]
        assert await silence.heard(GW) is True
        assert await silence.silent_since() == {} and await silence.woke_at(GW) > 0

    asyncio.run(_go())


def test_a_store_that_is_away_says_nothing(monkeypatch):
    async def _away():
        raise ConnectionError("gone")
    monkeypatch.setattr(silence, "_store", _away)

    async def _go():
        await silence.heard_nothing(GW)
        assert await silence.heard(GW) is False
        assert await silence.woke_at(GW) == 0.0 and await silence.silent_since() == {} and await silence.long_silent() == {}

    asyncio.run(_go())


# ── the returns of a route ──────────────────────────────────────────

def _letter(route: str, *, age_s: float = 600, retries: int = 0):
    row = _row(phase="pre_conversion", amount="0.4975", retries=retries)
    row.route_id, row.created_at = route, NOW - dt.timedelta(seconds=age_s)
    return row


def _setup(monkeypatch, store, rows, *, leg):
    """A keeper over `rows`, whose return leg answers `leg` = (ok, err, credited, tx) or a callable giving one. Returns
    (one pass, the legs sent, the ledger-free clock)."""
    from agentvault_registry.background_tasks import fx_router_keeper as fk
    from agentvault_registry.routers import teg_integration as ti
    from agentvault_registry.services import chat_federation as fed
    sent, due, clock = [], [], [NOW.timestamp()]

    async def _distribute(*a, **k):
        return "tx-fees", False, ""

    async def _two_pc(db, **kw):
        sent.append(kw)
        return leg() if callable(leg) else leg

    async def _resolve(db, did):
        return "teg-gw", "registry-gw"

    async def _peer(db, rid):
        return SimpleNamespace(trust_domain="gateway.example", base_url=GW)

    async def _ccy(db, target_peer=None, trust_domain=None):
        return "SBXA"

    async def _due_now(db, base):
        due.append(base)
    monkeypatch.setattr(ti, "_fee_collector_distribute", _distribute)
    monkeypatch.setattr(ti, "_fx_route_1to1_2pc", _two_pc)
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _resolve)
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _peer)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(fed, "due_now", _due_now)
    monkeypatch.setattr(fk, "_now", lambda: dt.datetime.fromtimestamp(clock[0], dt.timezone.utc))
    monkeypatch.setattr(fk.time, "time", lambda: clock[0])
    monkeypatch.setattr(silence.time, "time", lambda: clock[0])
    _no_rows(monkeypatch)
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    keeper = fk.FxRouterKeeper()

    def one_pass():
        db = _DB(rows)
        letters_at_their_turn(monkeypatch, db)
        return asyncio.run(keeper._process_dead_letters(db, SimpleNamespace(dead_letter_max_retries=8)))

    return SimpleNamespace(run=one_pass, sent=sent, due=due, clock=clock)


def _nothing(text):
    from agentvault_registry.routers import teg_integration as ti
    return False, ti._LegError(text, nothing_moved=True), "0", "tx"


def test_a_silent_try_does_not_count_and_the_return_waits_half_its_age(monkeypatch, store):
    row = _letter("r-1", age_s=600, retries=7)      # one refusal from the end
    w = _setup(monkeypatch, store, [row], leg=_nothing(SILENT_LEG))
    out = w.run()
    assert (row.status, row.retries, out["failed"], len(w.sent)) == ("pending", 7, 0, 1)
    assert "does not answer" in row.last_error and GW in store.h[silence.SINCE_KEY]
    w.clock[0] += 299
    w.run()
    assert len(w.sent) == 1, "it waits"
    w.clock[0] += 2
    w.run()
    assert len(w.sent) == 2, "half of ten minutes has passed"
    assert row.retries == 7


@pytest.mark.parametrize("how", ["the registry answered", "another registry answered"])
def test_an_answer_of_that_registry_ends_the_wait(monkeypatch, store, how):
    row = _letter("r-1", age_s=7200)
    w = _setup(monkeypatch, store, [row], leg=_nothing(SILENT_LEG))
    w.run()
    w.clock[0] += 5
    other = GW if how == "the registry answered" else "https://else.example"
    asyncio.run(silence.heard_nothing(other))
    assert asyncio.run(silence.heard(other)) is True
    w.run()
    assert len(w.sent) == (2 if other == GW else 1)


def test_a_silent_registry_is_asked_once_in_a_pass(monkeypatch, store):
    rows = [_letter(f"r-{n}", age_s=600) for n in (1, 2, 3)]
    w = _setup(monkeypatch, store, rows, leg=_nothing(SILENT_LEG))
    w.run()
    assert [s["memo"] for s in w.sent] == ["fxroute:r-1:dead-letter-refund"]
    assert [r.status for r in rows] == ["pending"] * 3 and [r.retries for r in rows] == [0, 0, 0]
    w.clock[0] += 1
    w.run()
    assert len(w.sent) == 1, "the other two wait with the first"


def test_returns_that_wait_do_not_stand_in_the_way_of_the_others(monkeypatch, store):
    rows = [_letter(f"r-{n:02d}", age_s=7200) for n in range(25)]
    w = _setup(monkeypatch, store, rows, leg=_nothing(SILENT_LEG))
    from agentvault_registry.background_tasks import fx_router_keeper as fk
    keeper_waits = {r.route_id: (w.clock[0] + 999, w.clock[0], GW) for r in rows[:22]}
    real = fk.FxRouterKeeper.__init__

    def _with_waits(self):
        real(self)
        self._waits.update(keeper_waits)
    monkeypatch.setattr(fk.FxRouterKeeper, "__init__", _with_waits)
    w = _setup(monkeypatch, store, rows, leg=(True, None, "0.5", "tx-refund"))
    w.run()
    assert [s["memo"].split(":")[1] for s in w.sent] == ["r-22", "r-23", "r-24"]


def test_after_its_days_a_silent_return_is_for_a_person(monkeypatch, store):
    row = _letter("r-1", age_s=14 * 86400 + 1)
    w = _setup(monkeypatch, store, [row], leg=_nothing(SILENT_LEG))
    out = w.run()
    assert (row.status, row.retries, out["failed"]) == ("failed", 0, 1)
    assert "has not answered for 14 days" in row.last_error


def test_a_refusal_counts_and_is_an_answer(monkeypatch, store):
    row = _letter("r-1", retries=7)
    asyncio.run(silence.heard_nothing(GW))
    w = _setup(monkeypatch, store, [row], leg=_nothing("2pc leg 400: Target TEG rejected transfer"))
    out = w.run()
    assert (row.status, row.retries, out["failed"]) == ("failed", 8, 1)
    assert w.due == [GW] and asyncio.run(silence.silent_since()) == {}


def test_a_return_that_arrives_after_silence_makes_what_waits_for_that_registry_due(monkeypatch, store):
    row = _letter("r-1")
    asyncio.run(silence.heard_nothing(GW))
    w = _setup(monkeypatch, store, [row], leg=(True, None, "0.5", "tx-refund"))
    w.run()
    assert row.status == "refunded" and w.due == [GW]
    w.run()
    assert w.due == [GW], "once: it is not silent any more"
