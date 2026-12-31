"""V0683 83-FE: a held sender's cross-currency payment answers 423 and says that nothing moved, on the FX booth and on
the FX route (an operator's origin through its gateway).

The TEG answers 423 only when the paying account's funds are held, before anything moved (core/funds_hold). The booth
read that 423 on its source lock as a plain refusal (400), and the route's 1:1 ingress as an outcome nobody knows (409):
a payment that waits for the hold then failed instead of waiting, since the A2A settle to a payee in another currency
reads only a 423 as "put the token back" (routers/a2a_payment._settle_via_transfer), and the 400 or 409 was kept under
the Idempotency-Key.

Drives the real booth (_fx_cross_currency_swap) alone and under the reserve route's origin (_fx_route_origin_reserve,
which converts at this frame's own booth), and the route's real 1:1 leg (_fx_route_1to1_2pc) alone and under the
route's origin (_fx_route_origin), with the TEG answered by a script (the harness of tests/test_payout_outcome). RED on
a6d2cf880: the booth and the reserve route answer 400, the leg's refusal is not marked as moving nothing, and the
origin answers 409.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import payout_outcome as po
from tests.peer_address_stub import address_is_shown
from tests.test_funds_hold_xreg_held_v0683 import HELD
from tests.test_payout_outcome import _TegClient, _booth, _leg, _nobody_in_quarantine, no_wait  # noqa: F401
from tests._doubles import no_open_transfers


@pytest.fixture(autouse=True)
def _no_list_of_sends(monkeypatch):
    """91-SI: an exchange writes its row before its first leg. This rig has no database behind that list; the list and what ends a row are
    proven on a real one in tests/test_exchange_row_91si_db.py."""
    no_open_transfers(monkeypatch)


# ------------------------------------------------------------------------------------------------ the booth
def test_the_booth_answers_a_held_sender_423_and_that_nothing_moved(monkeypatch, no_wait):
    e, client, held = _booth(monkeypatch, {"fx_swap_lock": [(423, HELD)]})
    assert isinstance(e, HTTPException) and e.status_code == 423, e
    assert "fh_test1" in e.detail and po.NO_FUNDS_MOVED in e.detail, e.detail
    assert po.error_moved_nothing(e.status_code, e.detail) is True          # the key is given back, not kept
    assert client.calls == ["fx_swap_lock"] and held == []                  # asked once; nothing to refund or hold


def test_control_the_booths_other_refusal_is_unchanged(monkeypatch, no_wait):
    e, _client, _held = _booth(monkeypatch, {"fx_swap_lock": [400]})
    assert isinstance(e, HTTPException) and e.status_code == 400, e


def test_the_reserve_routes_origin_answers_a_held_sender_423(monkeypatch, no_wait):
    # the reserve route's conversion is this frame's own booth, whose source lock debits the payer: its 423 reaches
    # the payer as it is, and the route goes no further
    async def _peer(db, reg):
        return SimpleNamespace(base_url="https://gd.example")

    async def _streak(reg):
        return 0

    async def _no_refusal(gd, gd_peer):
        return None

    async def _delegate(url, body):
        raise AssertionError("the route went on to its gateway after the booth refused")

    monkeypatch.setattr(ti, "_fx_route_enabled", lambda: True)
    monkeypatch.setattr(ti, "_fx_route_local_router_did", lambda: "did:theprotocol:router-here")
    monkeypatch.setattr(ti, "_fx_route_gateway_for_currency",
                        lambda ccy: {"router_did": "did:theprotocol:router-gd", "registry_id": "registry-gd",
                                     "teg_id": "teg-gd", "url": "https://gd.example"})
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _peer)
    monkeypatch.setattr(ti, "_fx_egress_breaker_state", _streak)
    monkeypatch.setattr(ti, "_fx_egress_breaker_threshold", lambda: 3)
    monkeypatch.setattr(ti, "_fx_route_gd_ledger_refusal", _no_refusal)
    monkeypatch.setattr(ti, "_fx_route_delegate", _delegate)
    monkeypatch.setenv("FRAME_CURRENCY", "SBXA")
    # the booth's own surroundings, as tests/test_payout_outcome._booth sets them
    monkeypatch.setenv("FX_ENABLED", "true")
    monkeypatch.setenv("FX_RATE_MODE", "fixed")
    monkeypatch.setattr(ti, "_fx_rate", lambda a, b: Decimal("1"))

    async def _none(*a, **k):
        return None

    async def _base(*a, **k):
        return "https://dest-teg.example:8443"
    held = []

    async def _dl(db, **kw):
        held.append(kw)
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _base)
    monkeypatch.setattr(ti, "_resolve_peer_fx_pool_pct", _none)
    monkeypatch.setattr(ti, "_emit_fx_event", lambda *a, **k: None)
    monkeypatch.setattr(ti, "_record_fx_dead_letter", _dl)
    client = _TegClient({"fx_swap_lock": [(423, HELD)]})
    monkeypatch.setattr(ti, "_get_teg_client", lambda: client)
    agent = SimpleNamespace(did="did:theprotocol:sender", spiffe_id="", mtls_enabled=False, id=1)
    req = SimpleNamespace(amount="2.0", receiver_did="did:theprotocol:receiver", message="")
    with pytest.raises(HTTPException) as e:
        asyncio.run(ti._fx_route_origin_reserve(None, agent, req, dest_ccy="SBXB"))
    assert e.value.status_code == 423, (e.value.status_code, e.value.detail)
    assert "fh_test1" in e.value.detail and po.NO_FUNDS_MOVED in e.value.detail, e.value.detail
    assert client.calls == ["fx_swap_lock"] and held == []


# ------------------------------------------------------------------------------------------------ the route
def test_the_routes_leg_marks_a_held_refusal_as_moving_nothing(monkeypatch):
    ok, err, credited, _tx = _leg(monkeypatch, [(423, HELD)])
    assert ok is False and credited == "0"
    assert getattr(err, "nothing_moved", False) is True and getattr(err, "held", False) is True, err
    assert "fh_test1" in str(err) and po.NO_FUNDS_MOVED in str(err), err


def test_control_a_held_answer_after_an_attempt_that_may_have_reached_the_teg_is_not_marked(monkeypatch):
    # the first attempt's connection dropped after it may have delivered the request: the money may have moved before
    # the hold landed, so the later 423 cannot say that nothing moved
    import httpx
    ok, err, _credited, _tx = _leg(monkeypatch, [httpx.RemoteProtocolError("dropped"), (423, HELD)])
    assert ok is False and getattr(err, "nothing_moved", False) is False and getattr(err, "held", False) is False, err


def _origin(monkeypatch, cross_teg):
    """The operator's origin (_fx_route_origin) up to its real 1:1 ingress, answered by `cross_teg`. Returns its
    HTTPException and the TEG client."""
    async def _peer(db, reg):
        return SimpleNamespace(base_url="https://gw.example")

    async def _none(*a, **k):
        return None

    async def _token(*a, **k):
        return "Bearer t"

    async def _url(*a, **k):
        return "https://gw-teg.example:8443"

    async def _delegate(url, body):
        raise AssertionError("the route went on to its gateway after the ingress was refused")

    monkeypatch.setattr(ti, "_fx_route_my_gateway",
                        lambda: {"registry_id": "registry-gw", "router_did": "did:theprotocol:router-gw",
                                 "teg_id": "teg-gw", "url": "https://gw.example"})
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _peer)
    monkeypatch.setattr(ti, "_fx_route_gateway_refusal", _none)
    monkeypatch.setattr(ti, "_fx_route_delegate", _delegate)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(ti, "_resolve_target_teg_url", _url)
    address_is_shown(monkeypatch, ti)
    monkeypatch.setattr(ti, "_emit_cross_registry_events", _none)
    monkeypatch.setattr(ti, "_emit_fx_route_event", lambda *a, **k: None)
    client = _TegClient({"add-partner": [200], "transfer": list(cross_teg)})
    monkeypatch.setattr(ti, "_get_teg_client", lambda: client)
    agent = SimpleNamespace(did="did:theprotocol:sender", spiffe_id="", mtls_enabled=False, id=1)
    req = SimpleNamespace(amount="10", receiver_did="did:theprotocol:receiver", message="")
    try:
        asyncio.run(ti._fx_route_origin(None, agent, req))
    except HTTPException as e:
        return e, client
    raise AssertionError("the route's origin answered without a refusal")


def test_the_routes_origin_answers_a_held_sender_423_and_that_nothing_moved(monkeypatch):
    e, client = _origin(monkeypatch, [(423, HELD)])
    assert e.status_code == 423, (e.status_code, e.detail)
    assert "fh_test1" in e.detail and po.NO_FUNDS_MOVED in e.detail and po.OUTCOME_UNKNOWN not in e.detail, e.detail
    assert po.error_moved_nothing(e.status_code, e.detail) is True
    assert client.calls.count("transfer") == 1                              # refused once, not asked again


def test_control_the_routes_origin_still_answers_an_empty_purse_402(monkeypatch):
    e, _client = _origin(monkeypatch, [402])
    assert e.status_code == 402, (e.status_code, e.detail)
