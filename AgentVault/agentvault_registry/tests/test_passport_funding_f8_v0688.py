"""F8: a passport buy opens from what its buyer's send delivered, not from whatever the gateway holds (the pieces; no database).

Until now the sweep opened a 'funding' order whenever the gateway's pool covered it, whoever had sent the units and for whatever order.
The buyer's send names its order (the message `agdep:<order id>`, which an FX route's last leg carries after its own name), and the
venue's TEG holds the completed rows. Pinned here, each piece alone; the sweep, the expiry and the late-arrival pass against rows on a real
Postgres are in tests/test_passport_funding_f8_v0688_db.py.

  mode         AGORA_PASSPORT_FUNDING_MODE: unset, empty and any word that is not exactly off, shadow or enforce read off; an unknown word
               is named in one log line, once; blanks around the word are ignored, its case is not
  reference    the text a buyer's send carries, and which memos name it (equal, or ending in a space and the reference)
  senders      the accounts whose send can fund an order: the buyer, this frame's FX router, its gateway's router; never more than 3
  read         arrivals_for reads what arrived for each order as a total the TEG sums in its query (no row cap), ten orders at a time from
               an hour before the oldest of them with each order's own senders; a read that fails is read again one order at a time, so
               only its own order stays unread; arrival_page reads the rows of one order's reference a page at a time and matches them
               again by memo AND sender
  request      FrameReaders.arrived_totals and arrived_page send receiver, window and references with senders; the older shapes are as before
  booking      units that arrived for an order that never opened go to ITS BUYER (never the row's sender), once per transfer
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentvault_registry.services import exchange_passport as ep
from agentvault_registry.services import forensic_readers as fr

SRC = Path(ep.__file__).resolve().parents[1]      # the source tree this test imported (agentvault_registry/)

ORDER = "3f1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6f01"
REF = f"agdep:{ORDER}"
BUYER = "did:theprotocol:rosa.example:buyer-1"
ROUTER = "did:theprotocol:eu.example:fx-router"
GW_ROUTER = "did:theprotocol:asia.example:fx-router"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def _order(oid=ORDER, buyer=BUYER, escrow="100", created=None):
    return SimpleNamespace(id=oid, agent_did=buyer, escrow_amount=Decimal(escrow),
                           created_at=created or NOW - timedelta(minutes=45))


def _row(tid, memo, sender=BUYER, credited="100", kind="cross"):
    return {"kind": kind, "transfer_id": tid, "sender": sender, "memo": memo, "credited": credited}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in ("AGORA_PASSPORT_FUNDING_MODE", "FX_ROUTER_DID", "FX_ROUTE_GATEWAY_REGISTRY_ID", "FX_ROUTE_GATEWAY_ROUTER_DID"):
        monkeypatch.delenv(name, raising=False)
    ep._UNKNOWN_FUNDING_MODES.clear()
    ep._SHADOW_SEEN.clear()
    ep._OTHER_SENDER_SEEN.clear()


# ── the mode ────────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("word,expected", [
    (None, "off"), ("", "off"), ("off", "off"), ("shadow", "shadow"), ("enforce", "enforce"),
    (" enforce ", "enforce"), ("\tshadow\n", "shadow"),
])
def test_the_mode_reads_exactly_the_three_words(monkeypatch, word, expected):
    if word is not None:
        monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", word)
    assert ep.funding_mode() == expected


@pytest.mark.parametrize("word", ["Enforce", "ENFORCE", "Shadow", "enforced", "enforce,shadow", "on", "true", "1", "yes", "strict", "enf0rce"])
def test_any_other_word_reads_off_and_is_named_once(monkeypatch, caplog, word):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", word)
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert [ep.funding_mode() for _ in range(3)] == ["off", "off", "off"]
    lines = [r.getMessage() for r in caplog.records if "AGORA_PASSPORT_FUNDING_MODE" in r.getMessage()]
    assert len(lines) == 1, lines
    assert repr(word) in lines[0]


def test_two_unknown_words_are_each_named_and_an_empty_one_is_not(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        for word in ("enfroce", "enfroce", "", "shdow", "enfroce"):
            monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", word)
            assert ep.funding_mode() == "off"
    named = [r.getMessage() for r in caplog.records if "AGORA_PASSPORT_FUNDING_MODE" in r.getMessage()]
    assert len(named) == 2, named


# ── the reference and the senders ───────────────────────────────────────────────────────────────────────────────────────
def test_the_reference_is_what_the_buyers_registry_sends():
    assert ep.deposit_reference(ORDER) == REF
    src = open(ep.__file__.replace("services/exchange_passport.py", "routers/exchange.py")).read()
    assert 'f"agdep:{venue[\'order_id\']}"' in src, "routers/exchange.py no longer sends the message this module reads"


@pytest.mark.parametrize("memo,carried", [
    (REF, True), (f"fxroute:r1:egress-local {REF}", True), (f"fxroute:r1:egress {REF}", True), (f"fxroute:r1:recovery {REF}", True),
    ("", False), (None, False), (7, False), (f"{REF}0", False), (f"x{REF}", False), (f"{REF} tail", False), (f"fxroute:r1:egress{REF}", False),
    (f"agdep:{ORDER[:-1]}", False), ("agdep:other", False), (f"fxroute:r1:egress agdep:{ORDER}x", False),
    (f"AGDEP:{ORDER}", False),
])
def test_which_memos_name_the_reference(memo, carried):
    assert ep._carries(memo, REF) is carried


def test_the_senders_are_the_buyer_and_this_frames_routers_without_repeats(monkeypatch):
    assert ep.funding_senders(BUYER) == [BUYER]
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    assert ep.funding_senders(BUYER) == [BUYER, ROUTER]
    monkeypatch.setenv("FX_ROUTE_GATEWAY_REGISTRY_ID", "registry-asia")
    monkeypatch.setenv("FX_ROUTE_GATEWAY_ROUTER_DID", GW_ROUTER)
    assert ep.funding_senders(BUYER) == [BUYER, ROUTER, GW_ROUTER]
    monkeypatch.setenv("FX_ROUTE_GATEWAY_ROUTER_DID", ROUTER)
    assert ep.funding_senders(BUYER) == [BUYER, ROUTER]
    assert ep.funding_senders(ROUTER) == [ROUTER]


def test_the_senders_never_pass_what_the_tegs_read_takes(monkeypatch):
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    monkeypatch.setenv("FX_ROUTE_GATEWAY_REGISTRY_ID", "registry-asia")
    monkeypatch.setenv("FX_ROUTE_GATEWAY_ROUTER_DID", GW_ROUTER)
    assert len(ep.funding_senders(BUYER)) <= 4


# ── the read of what arrived ────────────────────────────────────────────────────────────────────────────────────────────
class StandIn:
    """The TEG's reads as the registry asks them: the total per reference, a page of the rows of one reference, and the older read by memo."""
    def __init__(self, rows, boom=None, boom_refs=(), page=100):
        self.data, self.boom, self.boom_refs, self.page, self.calls = rows, boom, set(boom_refs), page, []

    def _hits(self, ref, senders):
        return {r["transfer_id"]: r for r in self.data if ep._carries(r["memo"], ref) and r["sender"] in set(senders)}

    async def arrived(self, **kw):
        self.calls.append(kw)
        if self.boom:
            raise self.boom
        return [r for r in self.data if r["memo"] in kw["memos"]]       # the older read: the receiving rows whose memo is one of these

    async def arrived_totals(self, **kw):
        self.calls.append(dict(kw, read="totals"))
        if self.boom:
            raise self.boom
        if self.boom_refs & {r["ref"] for r in kw["references"]}:
            raise fr.ReadFailed("the TEG answered HTTP 503")
        out = {}
        for r in kw["references"]:
            hits = self._hits(r["ref"], r["senders"])
            out[r["ref"]] = (len(hits), sum((ep._amount(h.get("credited")) for h in hits.values()), Decimal("0")))
        return out

    async def arrived_page(self, **kw):
        self.calls.append(dict(kw, read="page"))
        if self.boom:
            raise self.boom
        hits = sorted(t for t in self._hits(kw["ref"], kw["senders"]) if t > kw["after"])
        return [next(r for r in self.data if r["transfer_id"] == t) for t in hits[:self.page]], len(hits) > self.page

    legs = {}      # attached message -> the statuses of the TEG's rows that carry it

    booth: tuple = ()      # (89-PB) the ledger's rows of the booth's credits (attached message `fxref:<key>`)
    boom_booth = None
    truncated = False      # (89-PB) the read by message reached its cap

    async def rows_read(self, **kw):
        got = await self.rows(**kw)
        return got, {"messages_truncated": self.truncated}

    async def rows(self, **kw):
        if all(m.startswith("fxref:") for m in kw["attached_messages"]):  # (89-PB) the booth's credits, kept apart from the other reads
            self.booth_calls = getattr(self, "booth_calls", []) + [dict(kw)]
            if self.boom_booth:
                raise self.boom_booth
            return [r for r in self.booth if r["attached_message"] in kw["attached_messages"]]
        self.calls.append(dict(kw, read="rows"))
        if self.boom:
            raise self.boom
        return [{"transaction_id": f"leg-{i}", "status": st, "attached_message": m}
                for m in kw["attached_messages"] for i, st in enumerate(self.legs.get(m, []))]


@pytest.fixture
def teg(monkeypatch):
    def install(rows, boom=None, **kw):
        stand = StandIn(rows, boom, **kw)
        monkeypatch.setattr(fr, "FrameReaders", lambda db: stand)
        return stand
    return install


@pytest.mark.asyncio
async def test_a_send_that_names_the_order_from_its_buyer_is_what_arrived(teg):
    stand = teg([_row("t1", REF)])
    got = await ep.arrivals_for(None, [_order()], now=NOW)
    assert got == {ORDER: ep.Arrival(1, Decimal("100"))}
    call = stand.calls[0]
    assert call["receiver"] == ep.GATEWAY_DID and call["until"] == NOW
    assert call["references"] == [{"ref": REF, "senders": [BUYER]}]


@pytest.mark.asyncio
async def test_the_window_opens_an_hour_before_the_oldest_order_of_the_read(teg):
    stand = teg([])
    old, young = _order("o-old", created=NOW - timedelta(hours=5)), _order("o-young", created=NOW - timedelta(minutes=40))
    await ep.arrivals_for(None, [young, old], now=NOW)
    assert stand.calls[0]["since"] == NOW - timedelta(hours=6)


@pytest.mark.asyncio
async def test_an_fx_routes_last_leg_funds_through_this_frames_router(teg, monkeypatch):
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    teg([_row("t1", f"fxroute:r1:egress-local {REF}", sender=ROUTER, kind="local", credited="97.5")])
    assert (await ep.arrivals_for(None, [_order()], now=NOW))[ORDER] == ep.Arrival(1, Decimal("97.5"))


@pytest.mark.asyncio
async def test_a_router_of_another_frame_funds_nothing_here(teg, monkeypatch):
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    teg([_row("t1", f"fxroute:r1:egress {REF}", sender=GW_ROUTER)])
    assert (await ep.arrivals_for(None, [_order()], now=NOW))[ORDER] == ep.Arrival(0, Decimal("0"))


@pytest.mark.asyncio
async def test_a_teg_that_answers_the_whole_window_cannot_book_back_what_is_not_the_orders(teg):
    stand = teg([])

    async def whole_window(**kw):
        return [_row("t-other", "agdep:someone-elses-order"), _row("t-dust", REF, sender="did:theprotocol:stranger"),
                _row("t-mine", REF), _row("t-blank", ""), _row("t-late", f"{REF} extra")], False
    stand.arrived_page = whole_window
    found, nxt = await ep.arrival_page(None, _order(), now=NOW)
    assert found == {"t-mine": Decimal("100")} and nxt is None


@pytest.mark.asyncio
async def test_a_transfer_is_counted_once_and_two_sends_add_up(teg):
    teg([_row("t1", REF, credited="60"), _row("t1", REF, credited="60"), _row("t2", REF, credited="40")])
    assert (await ep.arrivals_for(None, [_order()], now=NOW))[ORDER] == ep.Arrival(2, Decimal("100"))


@pytest.mark.asyncio
@pytest.mark.parametrize("credited", [None, "", "abc", "-5", "0", "NaN"])
async def test_a_credited_amount_that_is_not_a_positive_number_counts_for_nothing(teg, credited):
    teg([_row("t1", REF, credited=credited)])
    assert (await ep.arrivals_for(None, [_order()], now=NOW))[ORDER] == ep.Arrival(1, Decimal("0"))


@pytest.mark.asyncio
async def test_each_order_names_only_its_own_senders_and_gets_only_its_own_total(teg, monkeypatch):
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    other = "did:theprotocol:rosa.example:buyer-2"
    a, b = _order("order-a", BUYER), _order("order-b", other)
    stand = teg([_row("ta", "agdep:order-a", sender=BUYER), _row("tb", "agdep:order-b", sender=other),
                 _row("tx", "agdep:order-a", sender=other)])
    got = await ep.arrivals_for(None, [a, b], now=NOW)
    assert got == {"order-a": ep.Arrival(1, Decimal("100")), "order-b": ep.Arrival(1, Decimal("100"))}
    sent = {r["ref"]: r["senders"] for r in stand.calls[0]["references"]}
    assert sent == {"agdep:order-a": [BUYER, ROUTER], "agdep:order-b": [other, ROUTER]}


@pytest.mark.asyncio
async def test_orders_are_read_ten_at_a_time(teg):
    stand = teg([])
    orders = [_order(f"o-{i:02d}") for i in range(23)]
    got = await ep.arrivals_for(None, orders, now=NOW)
    assert [len(c["references"]) for c in stand.calls] == [10, 10, 3]
    assert set(got) == {o.id for o in orders} and all(v == ep.Arrival(0, Decimal("0")) for v in got.values())


@pytest.mark.asyncio
async def test_a_failed_read_is_an_unread_order_never_an_empty_answer(teg):
    teg([], boom=fr.ReadFailed("the TEG answered HTTP 500"))
    assert await ep.arrivals_for(None, [_order()], now=NOW) == {ORDER: None}


@pytest.mark.asyncio
async def test_a_reference_that_fails_leaves_only_its_own_order_unread(teg):
    stand = teg([_row(f"t{i}", f"agdep:o-{i:02d}") for i in range(10)], boom_refs={"agdep:o-03"})
    orders = [_order(f"o-{i:02d}") for i in range(10)]
    got = await ep.arrivals_for(None, orders, now=NOW)
    assert got["o-03"] is None and all(got[f"o-{i:02d}"] == ep.Arrival(1, Decimal("100")) for i in range(10) if i != 3)
    assert [len(c["references"]) for c in stand.calls] == [10] + [1] * 10, "the batch, then each of its orders alone"


@pytest.mark.asyncio
async def test_a_read_is_not_started_when_the_cycle_has_no_time_left_and_is_bounded_by_what_is_left(teg):
    stand = teg([_row("t1", REF)])
    assert await ep.arrivals_for(None, [_order()], now=NOW, deadline=time.monotonic() - 1) == {ORDER: None}
    assert stand.calls == []
    await ep.arrivals_for(None, [_order()], now=NOW, deadline=time.monotonic() + 7)
    assert 5 < stand.calls[0]["timeout"] <= 7


@pytest.mark.asyncio
async def test_the_pages_of_a_heavy_reference_come_one_cursor_at_a_time_and_the_last_has_no_next(teg):
    stand = teg([_row(f"t{i:03d}", REF, credited="1") for i in range(250)], page=100)
    one, nxt = await ep.arrival_page(None, _order(), "", now=NOW)
    assert len(one) == 100 and nxt == "t099"
    two, nxt = await ep.arrival_page(None, _order(), nxt, now=NOW)
    assert len(two) == 100 and nxt == "t199" and not set(one) & set(two)
    three, nxt = await ep.arrival_page(None, _order(), nxt, now=NOW)
    assert len(three) == 50 and nxt is None
    assert [c["after"] for c in stand.calls] == ["", "t099", "t199"] and all(c["ref"] == REF for c in stand.calls)


@pytest.mark.asyncio
async def test_a_page_that_cannot_be_read_raises(teg):
    teg([], boom=fr.ReadFailed("the TEG answered HTTP 500"))
    with pytest.raises(fr.ReadFailed):
        await ep.arrival_page(None, _order(), "", now=NOW)


@pytest.mark.asyncio
@pytest.mark.parametrize("statuses,moved", [([], False), (["failed"], False), (["completed"], True), (["pending"], True), (["reversed"], True),
                                            (["failed", "completed"], True), (["COMPLETED"], True)])
async def test_the_deposit_leg_has_moved_unless_the_tegs_rows_for_it_are_all_failed_or_absent(teg, statuses, moved):
    stand = teg([])
    stand.legs = {f"exref:ord-{ORDER}:dep": statuses}
    assert await ep.deposit_leg_moved(None, _order()) is moved
    assert stand.calls[0]["attached_messages"] == [f"exref:ord-{ORDER}:dep"] and stand.calls[0]["read"] == "rows"


@pytest.mark.asyncio
async def test_the_deposit_leg_is_read_within_the_cycles_budget_and_an_unread_leg_raises(teg):
    stand = teg([])
    await ep.deposit_leg_moved(None, _order(), deadline=time.monotonic() + 6)
    assert 4 < stand.calls[0]["timeout"] <= 6
    with pytest.raises(ep._BudgetSpent):
        await ep.deposit_leg_moved(None, _order(), deadline=time.monotonic() - 1)
    teg([], boom=fr.ReadFailed("the TEG answered HTTP 500"))
    with pytest.raises(fr.ReadFailed):
        await ep.deposit_leg_moved(None, _order())


def test_the_leg_message_is_the_movers_key_as_the_tegs_row_carries_it():
    assert ep.deposit_leg_message("abc") == "exref:ord-abc:dep"
    src = open(ep.__file__).read()
    assert 'f"ord-{o.id}:dep"' in src, "the sweep's mover key is no longer the one the leg message is built from"


def test_the_async_lane_hands_the_senders_message_to_the_tegs_credit():
    from agentvault_registry.background_tasks import reactor_cross_frame_initiated as rc
    assert rc._credit_memo({"memo": REF}) == {"memo": REF}
    assert rc._credit_memo({"memo": f"fxroute:r1:egress {REF}"}) == {"memo": f"fxroute:r1:egress {REF}"}
    for none in ({}, {"memo": ""}, {"memo": None}, {"memo": 7}):
        assert rc._credit_memo(none) == {}, none
    assert len(rc._credit_memo({"memo": "x" * 900})["memo"]) == 500
    src = open(rc.__file__).read()
    assert src.count("**credit_memo") == 2, "the bulk proxy's payload and the single call's body both carry it"


@pytest.mark.parametrize("code,refused", [(400, True), (402, True), (403, True), (404, True), (409, True), (422, True), (429, True),
                                          (408, False), (200, False), (202, False), (500, False), (502, False), (503, False), (504, False)])
def test_only_a_definite_refusal_of_the_send_tells_the_venue(code, refused):
    import httpx
    answer = {"detail": "refused"} if code >= 300 else {"status": "completed"}      # the dispatcher's own words, no rail's
    assert ep.send_definitely_refused(httpx.Response(code, json=answer)) is refused


@pytest.mark.parametrize("code,words,refused", [
    (409, "FX route ingress failed (outcome not known): do not send it again", False),
    (409, "the ingress is parked at the gateway: insufficient balance", False),
    (409, "Transaction with this key is already in progress", False),
    (503, "the payment was not sent (no funds moved)", True),
    (403, "Org spend ceiling exceeded (no funds moved)", True),
])
def test_a_rails_refusal_is_proven_by_its_words_not_its_status(code, words, refused):
    """92-UK2: a 409 is also answered when the units have left."""
    import httpx
    answer = {"detail": {"smart_send_method": "fx", "via": "/api/v1/teg/fx-route", "inner": words}}
    assert ep.send_definitely_refused(httpx.Response(code, json=answer)) is refused


async def test_the_buyers_notice_names_the_order_the_agent_and_that_it_failed(monkeypatch):
    sent = []

    async def peer(db, name, method, path, body=None, **kw):
        sent.append((name, method, path, body))
        return 200, {"ok": True}
    monkeypatch.setattr(ep, "peer_request", peer)
    assert await ep.tell_venue_send_refused(None, "venue-reg", "o-1", "did:theprotocol:a:b", 402) is True
    assert sent == [("venue-reg", "POST", "/api/v1/federation/agora-order-funded",
                     {"order_id": "o-1", "agent_did": "did:theprotocol:a:b", "failed": True, "note": "funding send refused: HTTP 402"})]


@pytest.mark.parametrize("how", ["error", "answer"])
async def test_the_buyers_notice_that_cannot_be_delivered_changes_nothing_for_its_caller(monkeypatch, how):
    async def peer(db, name, method, path, body=None, **kw):
        if how == "error":
            raise ep.PassportError(502, "peer unreachable")
        return 403, {"detail": "no"}
    monkeypatch.setattr(ep, "peer_request", peer)
    assert await ep.tell_venue_send_refused(None, "venue-reg", "o-1", "did:theprotocol:a:b", 402) is False


def test_the_buyers_route_tells_the_venue_only_in_the_branch_of_a_definite_refusal_and_before_it_raises():
    import ast
    src = (SRC / "routers" / "exchange.py").read_text(encoding="utf-8")
    route = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_passport_order")
    calls = [n for n in ast.walk(route) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "tell_venue_send_refused"]
    # two other places state their own reason: an order no amount could be sized for (89-PF) and a 2xx that says "failed" (92-UK2)
    assert len(calls) == 3 and sum(1 for c in calls if any(k.arg == "why" for k in c.keywords)) == 2, "one place tells the venue of a refused send"
    calls = [c for c in calls if not any(k.arg == "why" for k in c.keywords)]
    branch = next(n for n in ast.walk(route) if isinstance(n, ast.If) and ast.unparse(n.test) == "sr.status_code not in (200, 201, 202)")
    guard, *after = branch.body
    assert ast.unparse(guard.test) == "not passport.send_definitely_refused(sr)" and isinstance(guard.body[-1], ast.Raise)
    assert any(c is calls[0] for n in after for c in ast.walk(n)), "the venue is told only after the proof"
    first_answer = min(n.lineno for stmt in after for n in ast.walk(stmt) if isinstance(n, ast.Raise))
    assert calls[0].lineno < first_answer, "told first, then the caller's own answer"


# ── the request to the TEG ────────────────────────────────────────────────────�
class Teg:
    def __init__(self, answer=None):
        self.bodies, self.answer = [], answer if answer is not None else {"arrived": []}

    async def post(self, path, body, timeout=None):
        self.bodies.append((path, body, timeout))
        return self.answer


def _readers(answer=None):
    teg = Teg(answer)
    r = fr.FrameReaders(None, frame="eu", teg=SimpleNamespace(base_url="http://teg", api_prefix="/api/v1", _client=None))
    r._teg_post = teg.post
    return r, teg


TOTALS = {"references": [{"ref": REF, "count": 3, "credited_total": "97.5"}], "arrived": [], "truncated": False, "paged": True}


@pytest.mark.asyncio
async def test_a_read_of_totals_sends_a_receiver_a_window_and_the_references_with_their_senders_and_no_rows():
    r, teg = _readers(TOTALS)
    got = await r.arrived_totals(receiver="gw", since=NOW - timedelta(hours=2), until=NOW,
                                 references=[{"ref": REF, "senders": [BUYER, BUYER, ROUTER]}], timeout=4.0)
    path, body, timeout = teg.bodies[0]
    assert path == "arrived" and timeout == 4.0
    assert body == {"receiver": "gw", "since": (NOW - timedelta(hours=2)).isoformat(), "until": NOW.isoformat(),
                    "references": [{"ref": REF, "senders": [BUYER, ROUTER]}]}
    assert got == {REF: (3, Decimal("97.5"))}


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [
    {"error": "the TEG answered HTTP 500"},
    {"arrived": [_row("t", REF)], "truncated": False},                                    # a TEG that does not know the word: the window's rows
    {"references": []},                                                                    # it left the reference out
    {"references": [{"ref": REF, "count": "x", "credited_total": "1"}]},
    {"references": [{"ref": REF, "count": 1, "credited_total": "NaNx"}]},
    {"references": [{"ref": REF}]},
    {"references": "nope"},
])
async def test_a_read_of_totals_that_does_not_answer_for_every_reference_raises(answer):
    r, _ = _readers(answer)
    with pytest.raises(fr.ReadFailed):
        await r.arrived_totals(receiver="gw", since=NOW, until=NOW, references=[{"ref": REF, "senders": [BUYER]}])


@pytest.mark.asyncio
async def test_a_page_read_names_one_reference_and_the_cursor_and_returns_the_rows_and_whether_more_follow():
    rows = [_row("t1", REF), _row("t2", REF)]
    r, teg = _readers({"arrived": rows, "truncated": True, "paged": True, "references": []})
    got, more = await r.arrived_page(receiver="gw", since=NOW - timedelta(hours=2), until=NOW, ref=REF, senders=[BUYER, BUYER], after="t0")
    assert got == rows and more is True
    assert teg.bodies[0][1] == {"receiver": "gw", "since": (NOW - timedelta(hours=2)).isoformat(), "until": NOW.isoformat(), "rows": True,
                                "after": "t0", "references": [{"ref": REF, "senders": [BUYER]}]}


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [{"error": "the TEG answered HTTP 500"}, {"arrived": [_row("t", REF)], "truncated": True}])
async def test_a_page_read_that_failed_or_came_from_a_teg_that_does_not_page_raises(answer):
    r, _ = _readers(answer)
    with pytest.raises(fr.ReadFailed):
        await r.arrived_page(receiver="gw", since=NOW, until=NOW, ref=REF, senders=[BUYER])


@pytest.mark.asyncio
async def test_the_older_shapes_send_what_they_sent():
    r, teg = _readers()
    await r.arrived(transfer_ids=["a", "a", "b"])
    await r.arrived(receiver="gw", sender="s", memos=["m", "m"], since=NOW, until=NOW)
    assert teg.bodies[0][1] == {"transfer_ids": ["a", "b"]}
    assert teg.bodies[1][1] == {"receiver": "gw", "since": NOW.isoformat(), "until": NOW.isoformat(), "sender": "s", "memos": ["m"]}


@pytest.mark.asyncio
async def test_a_failed_or_capped_answer_raises_on_the_older_read():
    r, _ = _readers({"error": "the TEG answered HTTP 500"})
    with pytest.raises(fr.ReadFailed):
        await r.arrived(receiver="gw", since=NOW, until=NOW, memos=["m"])
    r, _ = _readers({"arrived": [_row("t", REF)], "truncated": True})
    with pytest.raises(fr.ReadFailed):
        await r.arrived(receiver="gw", since=NOW, until=NOW, memos=["m"])


@pytest.mark.asyncio
async def test_a_timeout_is_never_more_than_the_tegs_own_and_never_less_than_half_a_second(monkeypatch):
    seen = []

    class Client:
        async def post(self, url, json=None, headers=None, timeout=None):
            seen.append(timeout)
            return SimpleNamespace(status_code=200, json=lambda: {"arrived": []})
    r = fr.FrameReaders(None, frame="eu", teg=SimpleNamespace(base_url="http://teg", api_prefix="/api/v1", _client=Client()))
    for asked in (None, 100.0, 4.0, 0.01):
        await r._teg_post("arrived", {}, asked)
    assert seen == [fr.TEG_TIMEOUT, fr.TEG_TIMEOUT, 4.0, 0.5]


# ── the booking back ────────────────────────────────────────────────────────────────────────────────────────────────────
class Db:
    def __init__(self, booked=()):
        self.booked = set(booked)
        self.asked = []

    async def execute(self, stmt, params=None):
        self.asked.append(params)
        refs = (params or {}).get("refs", [])
        return SimpleNamespace(all=lambda: [(r,) for r in refs if r in self.booked])


@pytest.fixture
def ledger(monkeypatch):
    credits = []

    async def home(db, did):
        return {BUYER: "registry-rosa"}.get(did)

    async def add(db, did, home_registry, amount, origin, ref):
        credits.append((did, home_registry, amount, origin, ref))

    monkeypatch.setattr(ep.svc, "_foreign_home", home)
    monkeypatch.setattr(ep.svc, "_add_gateway_credit", add)
    return credits


@pytest.mark.asyncio
async def test_units_that_arrived_go_back_to_the_buyer_one_credit_per_transfer(ledger):
    n = await ep.book_unfunded(Db(), _order(), {"t1": Decimal("60"), "t2": Decimal("40")}, "expiry")
    assert n == 2
    assert ledger == [(BUYER, "registry-rosa", Decimal("60"), "unfunded", "unfunded-t1"),
                      (BUYER, "registry-rosa", Decimal("40"), "unfunded", "unfunded-t2")]


@pytest.mark.asyncio
async def test_a_transfer_already_booked_back_is_not_booked_again(ledger):
    n = await ep.book_unfunded(Db(booked={"unfunded-t1"}), _order(), {"t1": Decimal("60"), "t2": Decimal("40")}, "late")
    assert n == 1 and [c[4] for c in ledger] == ["unfunded-t2"]
    assert await ep.book_unfunded(Db(booked={"unfunded-t1", "unfunded-t2"}), _order(), {"t1": Decimal("60"), "t2": Decimal("40")}, "late") == 0


@pytest.mark.asyncio
async def test_a_transfer_that_credited_nothing_books_nothing(ledger):
    assert await ep.book_unfunded(Db(), _order(), {"t1": Decimal("0")}, "expiry") == 0
    assert await ep.book_unfunded(Db(), _order(), {}, "expiry") == 0
    assert ledger == []


@pytest.mark.asyncio
async def test_a_buyer_whose_home_is_not_known_is_named_and_nothing_is_booked(ledger, caplog):
    stranger = _order("o-x", buyer="did:theprotocol:nowhere:stranger")
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await ep.book_unfunded(Db(), stranger, {"t1": Decimal("5")}, "expiry") == 0
    assert ledger == []
    assert any("o-x" in r.getMessage() and "no known home" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_the_credit_names_the_buyer_even_when_a_router_sent_the_units(ledger):
    # the order's buyer, not whoever the arriving row names as its sender (for an FX buy that is a router)
    order = _order()
    await ep.book_unfunded(Db(), order, {"t-from-router": Decimal("97.5")}, "expiry")
    assert [c[0] for c in ledger] == [BUYER] and ROUTER not in [c[0] for c in ledger]


# ── arrivals from an account enforce would not count (shadow measures them) ─────────────────────────────────────────────────
PRINCIPAL = "did:theprotocol:rosa.example:principal-1"        # a walletless subagent's funding send comes from its principal's purse
STRANGER_ELSEWHERE = "did:theprotocol:elsewhere.example:stranger"


@pytest.mark.parametrize("did,domain", [(BUYER, "rosa.example"), ("did:theprotocol:a.b:c", "a.b"), ("did:theprotocol:x", ""), ("agent-7", ""),
                                        (None, ""), (7, ""), ("", ""), ("urn:theprotocol:a.b:c", "")])
def test_the_trust_domain_a_did_names(did, domain):
    assert ep._domain(did) == domain


@pytest.mark.asyncio
async def test_what_arrived_under_the_exact_reference_from_an_account_not_named_is_found_whoever_sent_it(teg, monkeypatch):
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    stand = teg([_row("t-principal", REF, sender=PRINCIPAL, credited="99.5"), _row("t-buyer", REF, sender=BUYER),
                 _row("t-router", REF, sender=ROUTER), _row("t-stranger", REF, sender=STRANGER_ELSEWHERE, credited="3"),
                 _row("t-route-leg", f"fxroute:r1:egress {REF}", sender=STRANGER_ELSEWHERE), _row("t-other-order", "agdep:other", sender=PRINCIPAL)])
    got = await ep.other_sender_arrivals(None, [_order()], now=NOW)
    assert got == {ORDER: {"t-principal": (PRINCIPAL, Decimal("99.5")), "t-stranger": (STRANGER_ELSEWHERE, Decimal("3"))}}
    call = stand.calls[0]
    assert call["memos"] == [REF] and call["receiver"] == ep.GATEWAY_DID and "references" not in call
    assert call["since"] == NOW - timedelta(minutes=45) - timedelta(hours=1) and call["until"] == NOW


@pytest.mark.asyncio
async def test_a_teg_that_answers_more_than_the_exact_reference_adds_nothing_here(teg):
    stand = teg([])

    async def whole_window(**kw):
        return [_row("t1", "agdep:other", sender=PRINCIPAL), _row("t2", "", sender=PRINCIPAL), _row("t3", f"{REF} tail", sender=PRINCIPAL),
                {"sender": PRINCIPAL, "memo": REF, "credited": "5"}, _row("t4", REF, sender=""),
                _row("t5", f"fxroute:r1:egress {REF}", sender=PRINCIPAL)]
    stand.arrived = whole_window
    assert (await ep.other_sender_arrivals(None, [_order()], now=NOW))[ORDER] == {}


@pytest.mark.asyncio
async def test_the_other_sender_read_takes_ten_orders_at_a_time(teg):
    stand = teg([])
    await ep.other_sender_arrivals(None, [_order(f"o-{i:02d}") for i in range(12)], now=NOW)
    assert [len(c["memos"]) for c in stand.calls] == [10, 2]


@pytest.mark.asyncio
async def test_a_principal_of_the_buyers_home_is_counted_once_and_named(teg, caplog):
    teg([_row("t-principal", REF, sender=PRINCIPAL, credited="99.5"), _row("t-far", REF, sender=STRANGER_ELSEWHERE, credited="3"),
         _row("t-blank", REF, sender="did:nohome", credited="2")])
    same, other, unknown = (ep._OTHER_SENDER.labels(h)._value.get() for h in ("same_home", "other_home", "unknown"))
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await ep.note_other_senders(None, [_order()]) == 3
        assert await ep.note_other_senders(None, [_order()]) == 0, "a transfer is noted once"
    assert [ep._OTHER_SENDER.labels(h)._value.get() for h in ("same_home", "other_home", "unknown")] == [same + 1, other + 1, unknown + 1]
    lines = [r.getMessage() for r in caplog.records if "from " in r.getMessage() and "enforce would not count it" in r.getMessage()]
    assert len(lines) == 3
    assert any(PRINCIPAL in l and "is the buyer's" in l and "t-principal" in l and ORDER in l for l in lines)
    assert any(STRANGER_ELSEWHERE in l and "is not the buyer's" in l for l in lines)
    assert any("did:nohome" in l and "is not known to be" in l for l in lines)


@pytest.mark.asyncio
async def test_an_arrival_that_credited_nothing_is_not_noted(teg):
    teg([_row("t1", REF, sender=PRINCIPAL, credited="0")])
    assert await ep.note_other_senders(None, [_order()]) == 0


@pytest.mark.asyncio
async def test_a_failed_read_of_other_senders_is_logged_and_never_raises(teg, caplog):
    teg([], boom=fr.ReadFailed("the TEG answered HTTP 500"))
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await ep.note_other_senders(None, [_order()]) == 0
    assert any("other senders failed" in r.getMessage() for r in caplog.records)
    assert await ep.note_other_senders(None, []) == 0
