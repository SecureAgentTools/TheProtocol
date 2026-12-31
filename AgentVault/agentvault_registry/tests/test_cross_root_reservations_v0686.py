"""V0686 86-TX, the rules that need no database: what a payout promised to a payee on a partner root's frame may hold, what is kept of the
other ledger's answer, and that a transfer which names no promise is the request it always was (services/cross_root_reservations). The ways such a
payment ends are in test_a2a_cross_root_v0686_db and test_cross_root_reservations_v0686_db.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from agentvault_registry.routers import teg_integration as ti, teg_send as ts
from agentvault_registry.services import cross_root_reservations as crr, regulated_transfers as rt

PAYEE = "did:theprotocol:bframe.example.com:11111111-2222-4333-8444-555555555555"
PROMISE = {"act": "a2a", "reference": "a-token-id"}


def test_a_transfer_that_names_no_promise_is_the_request_it_always_was():
    """Its answer is kept under a hash of this body, and the published schema offers the field to nobody."""
    asked = {"receiver_did": PAYEE, "amount": "10", "message": None}
    assert ti.CrossRegistryTransferRequest(receiver_did=PAYEE, amount="10").model_dump(mode="json") == asked
    assert json.loads(ti.CrossRegistryTransferRequest(receiver_did=PAYEE, amount="10").model_dump_json()) == asked
    named = ti.CrossRegistryTransferRequest(receiver_did=PAYEE, amount="10", commitment=PROMISE)
    assert named.model_dump(mode="json") == {**asked, "commitment": PROMISE}, "one that names its promise is another request"
    for model in (ti.CrossRegistryTransferRequest, ts.SmartSendRequest):
        assert "commitment" not in json.dumps(model.model_json_schema()), model.__name__


@pytest.mark.parametrize("bad", [{"act": "A2A", "reference": "x"}, {"act": "a2a", "reference": ""}, {"act": "a2a", "reference": "x" * 129}, {"act": "a2a"}])
def test_a_promise_names_an_act_and_what_it_pays(bad):
    with pytest.raises(ValidationError):
        crr.TransferCommitment(**bad)


@pytest.mark.parametrize("read, name, default, zero", [
    (crr.margin_pct, "TREATY_RESERVE_MARGIN_PCT", "5", True), (crr.work_share_pct, "TREATY_WORK_CAP_SHARE", "50", False),
    (lambda: crr.act_share_pct("a2a"), "TREATY_A2A_CAP_SHARE", "20", False)])
def test_a_share_that_is_no_percentage_reads_as_the_default(monkeypatch, read, name, default, zero):
    monkeypatch.delenv(name, raising=False)
    assert read() == Decimal(default)
    for value, means in (("12.5", "12.5"), (" 100 ", "100"), ("", default), ("100.1", default), ("-1", default), ("NaN", default), ("Infinity", default),
                         ("many", default), ("0", "0" if zero else default)):
        monkeypatch.setenv(name, value)
        assert read() == Decimal(means), value
    assert crr.act_share_pct("guild") is None, "an act without a limit of its own"


def test_the_room_asked_for_covers_the_payee_the_fee_and_the_margin(monkeypatch):
    monkeypatch.delenv("TREATY_RESERVE_MARGIN_PCT", raising=False)
    assert crr.most(SimpleNamespace(net=Decimal("4.975"), fee_to_collector=Decimal("0.025"))) == Decimal("5.25")
    assert crr.most(SimpleNamespace(net=Decimal("0.0000001"), fee_to_collector=Decimal("0"))) == Decimal("0.000001"), "rounded up, never to nothing"
    monkeypatch.setenv("TREATY_RESERVE_MARGIN_PCT", "0")
    assert crr.most(SimpleNamespace(net=Decimal("4.975"), fee_to_collector=Decimal("0.025"))) == Decimal("5")


def test_of_a_ledgers_numbers_the_known_ones_are_kept_as_plain_numbers():
    room = {"window_hours": 24, "cap": "500", "moved": "0.000000000000000001", "work_moved": "0", "reserved": "5.25", "room": "494.75",
            "reserved_by_act": {"a2a": {"open": 1, "amount": "5.25"}}}
    assert crr._figures(room) == room
    for value in ("-1", "1e9", "1.", ".5", "", "1,5", " 1", "1\n", "9" * 31, "1." + "0" * 19, "\u0663", 1, 1.5, None, True, ["1"], {"a": 1}):
        assert crr._figures({**room, "cap": value})["cap"] is None, value
    for value in (-1, "24", 1.0, True, None, 1_000_000):
        assert crr._figures({**room, "window_hours": value})["window_hours"] is None, value
        assert crr._figures({**room, "reserved_by_act": {"a2a": {"open": value, "amount": "1"}}})["reserved_by_act"] == {}, value
    assert crr._figures({"another": "x" * 10_000, "reserved_by_act": {"another": {"open": 1, "amount": "1"}}}) == {
        **dict.fromkeys(("window_hours", "cap", "moved", "work_moved", "reserved", "room")), "reserved_by_act": {}}
    assert crr._figures(None) is None and crr._figures(["500"]) is None


def test_a_sentence_from_the_other_side_is_one_printable_line_without_its_routes_name():
    def _says(body):
        return crr._sentence(httpx.Response(429, json=body))
    assert _says({"message": "fx/reservation: The cap leaves 3; nothing was reserved"}) == "The cap leaves 3"
    assert _says({"detail": "fx/reservations: not\nnow \x07"}) == "not now"
    assert _says({"message": "x" * 3000}) == "x" * 417 + "..." and _says({}) == "{}" and _says([]) == "[]"
    assert crr._sentence(httpx.Response(502, text="<html>no\tgateway</html>")) == "<html>no gateway</html>"
    assert crr.why_of("The reserve is empty (no funds moved): try again") == "The reserve is empty: try again"


def test_a_payout_refused_for_more_than_its_room_says_that_the_price_moved():
    """The words are the ledger's own (core/fx_reservations.move_refusal; pinned there by its test_the_sentences_a_paying_registry_reads)."""
    said = ("FX swap refused at destination (source refunded) (no funds moved): HTTP 403: fx/move: reservation crr_1 keeps 5.25 and the move asks 6: "
            "while the treaty winds down only the amount it keeps moves")
    assert crr._price_moved(said) == "The price moved past the margin kept for this payment, so the payment waits. " + said
    for other in ("HTTP 403: fx/move: reservation crr_1 is closed", "", None, {"detail": "x"}):
        assert crr._price_moved(other) is other


def test_the_acts_a_frame_takes_promises_for_are_the_ones_switched_on(monkeypatch):
    for mode, named in (("on", ["a2a"]), ("closing", []), ("off", []), ("", []), ("ON", ["a2a"]), ("perhaps", [])):
        monkeypatch.setenv("TREATY_A2A_MODE", mode)
        assert crr.acts_on() == named, mode
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    assert crr.acts_on() == [], "an act whose payouts take no reservation in this build is not named"
    monkeypatch.setenv("TREATY_CONTRACTS_MODE", "on")
    assert crr.acts_on() == ["contracts"]          # V0688 87-TC: a contract's milestones are paid out of a reservation each
    monkeypatch.setenv("TREATY_GUILD_MODE", "on")
    assert crr.acts_on() == ["guild", "contracts"]


def test_the_pages_view_of_this_frames_own_ledger():
    since = dt.datetime(2026, 12, 18, tzinfo=dt.timezone.utc).isoformat()
    entry = {"cap": "50", "used": "7", "work_moved": "2", "reserved": "3", "room": "40", "open": [
        {"reservation_id": "crr_1", "act": "a2a", "payee_did": PAYEE, "amount": "3", "placed_at": since}, "x"]}
    assert crr.inbound_for_page(entry, currency="ECU", window_hours=24) == {
        "currency": "ECU", "window_hours": 24, "cap": "50", "moved": "7", "work_moved": "2", "reserved": "3", "room": "40",
        "open": [{"id": "crr_1", "act": "a2a", "payee_did": PAYEE, "amount": "3", "since": since}], "error": None}
    assert crr.inbound_for_page({"cap": "50", "used": "7"}, currency="ECU", window_hours=24) is None, "a ledger that keeps no reservations yet"
    assert crr.inbound_for_page(None, currency="ECU", window_hours=24) is None
    unread = crr.inbound_for_page({"cap": "50", "open": None, "error": "not read"}, currency="ECU", window_hours=24)
    assert (unread["open"], unread["error"], unread["cap"]) == (None, "not read", "50")


class _Drips:
    """A client whose answers begin and never end: every read of one brings a byte in time."""

    def __init__(self):
        self.asked = []

    async def _answer(self, url, timeout):
        self.asked.append((url, timeout))
        await asyncio.sleep(30)

    async def post(self, url, *, json=None, headers=None, timeout=None):
        return await self._answer(url, timeout)

    async def get(self, url, *, headers=None, timeout=None):
        return await self._answer(url, timeout)


async def test_a_call_to_a_partners_ledger_ends_whatever_it_sends(monkeypatch):
    """Its answer has to be whole in time. One that is not is read as none: a payment it may have made is never read as refused."""
    client, theirs = _Drips(), "https://ledger.example.net:8443"
    monkeypatch.setattr(ti, "_get_teg_client", lambda: client)
    monkeypatch.setattr(ti, "_whole_within", lambda key, timeout: None if key else 0.05)
    monkeypatch.setenv("FX_LEG_RESOLVE_DELAYS", "0")
    move = {"from_did": "a", "to_did": "b", "amount": Decimal("1"), "reason": "fx_swap_credit", "idem_key": "key-1"}
    for call in (lambda: ti._partner_teg_post(theirs, "/list", {}, timeout=15.0), lambda: ti._fx_teg_move(theirs, "", **move),
                 lambda: ti._fx_read_reserve(theirs, "")):
        client.asked.clear()
        with pytest.raises(httpx.ReadTimeout):
            await asyncio.wait_for(call(), 5)
        assert len(client.asked) == 1, "it may have arrived: it is not sent again on its own"
    state, answer, why = await asyncio.wait_for(ti._fx_move_until_known(theirs, "", **move), 5)
    assert (state, answer) == ("unknown", None) and "ReadTimeout" in why


async def test_how_long_a_call_may_take_with_its_whole_answer(monkeypatch):
    """A partner's ledger is called without a key, and a connection that was never made still says so first. This network's own has no such end."""
    asked = []

    async def _call(client, url, *, timeout, whole=None, **_k):
        asked.append((timeout, whole))
        return httpx.Response(200, json={"balance": "7"}, request=httpx.Request("GET", url))
    for name in ("_teg_post_with_retry", "_teg_get_with_retry"):
        monkeypatch.setattr(ti, name, _call)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: None)
    monkeypatch.setenv("TEG_API_BASE_URL", "http://own-ledger:8080")          # V0691 90-SM: own is told by the address
    for base, key in (("https://ledger.example.net", ""), ("http://own-ledger:8080", "own-key")):
        assert await ti._fx_read_reserve(base, key) == Decimal("7")
        await ti._fx_teg_move(base, key, from_did="a", to_did="b", amount=Decimal("1"), reason="r", idem_key="key-1", timeout=20.0)
    await ti._partner_teg_post("https://ledger.example.net", "/list", {}, timeout=15.0)
    assert asked == [(10.0, 15.0), (20.0, 25.0), (10.0, None), (20.0, None), (15.0, 20.0)]


@pytest.mark.parametrize("balance, reads", [("0", "0"), ("12.5", "12.5"), ("999999999999999999.9", "999999999999999999.9"), ("1e18", None), ("-0.1", None),
                                            ("NaN", None), ("-Infinity", None), ("sNaN", None)])
async def test_a_reserve_is_a_number_a_ledger_can_hold(monkeypatch, balance, reads):
    async def _get(client, url, **_k):
        return httpx.Response(200, json={"balance": balance}, request=httpx.Request("GET", url))
    monkeypatch.setattr(ti, "_teg_get_with_retry", _get)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: None)
    if reads is not None:
        assert await ti._fx_read_reserve("https://ledger.example.net", "") == Decimal(reads)
        return
    with pytest.raises(ValueError, match="no amount a ledger can hold"):
        await ti._fx_read_reserve("https://ledger.example.net", "")


def test_without_a_secret_of_its_own_a_registry_marks_no_settlement(monkeypatch):
    monkeypatch.setenv("API_KEY_SECRET", "k3J9-vQ7x-Lm2p-Zr8w-Tn5b-Yh4d-Gf6s")
    assert rt.can_mark() is True and rt.settlement_marker("a-key", b"{}")
    monkeypatch.setenv("API_KEY_SECRET", "")
    assert rt.can_mark() is False
