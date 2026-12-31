"""V0680 80-FX (order gwo_19ae23e15b1d5bddd23590d1): a frame pairs FX with a LIST of frames, each reached through its own entry.

Read first (the hand-in has the inventory): the engine already takes a list, as the legacy A/B/C triangle did (FX_ROUTE_PEERS a list,
TEG_SIDECAR_MAP a map, a reserve per frame, the keeper's anchor among all frame rows). What assumed ONE peer: every reader derived a
frame peer's TEG from the peer ROW's name (teg-layer-<row slug>), and the single rate took FX_ROUTE_PEERS[0] whatever its counterpart.
Measured 2026-11-29 on Sandbox R: its row for Beta is 'Sandbox Beta', its sidecar key sbx-beta, so its keeper's read of Beta's reserve
answered 404 every minute, its reserve sat at the 50000 floor and SBXR was priced 2:1 against SBXA and SBXB on every frame.

Pinned, through the real functions with the TEG ids each one asks recorded:
  * ONE entry or none (production: EU and ASIA pair with each other only): every reader asks the ids it derived, byte for byte;
  * two entries: each currency reaches its own entry's TEG, whatever the row is named (R's keeper, the rates, the single rate);
  * a currency no entry settles is refused by its own sentence, the swap before any leg (no funds moved).
RED before: _fx_peer_teg_ids and FxPeerNotPaired did not exist, and each reader asked the row-name ids.
"""
from __future__ import annotations

import asyncio
import inspect
import json
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as T

EU_SHAPE = [{"currency": "ACU", "registry_id": "asia", "teg_id": "teg-layer-asia", "router_did": "did:theprotocol:fx-asia"}]
R_SHAPE = [{"currency": "SBXA", "registry_id": "sbx-alpha", "teg_id": "teg-layer-sbx-alpha", "router_did": "did:theprotocol:fx-a"},
           {"currency": "SBXB", "registry_id": "sbx-beta", "teg_id": "teg-layer-sbx-beta", "router_did": "did:theprotocol:fx-b"}]


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _route(fn):
    return getattr(fn, "__wrapped__", fn)


@pytest.fixture
def fx(monkeypatch):
    """The FX switches on, the TEG answers recorded: {"asked": [(teg_id, registry_id)]}; reserves per currency."""
    state = {"asked": [], "reserve": {}}
    monkeypatch.setenv("FX_ENABLED", "true")
    monkeypatch.setenv("FX_RATE_MODE", "pool")
    monkeypatch.delenv("FX_ROUTE_ENABLED", raising=False)
    monkeypatch.setitem(T._FX_RATE_CACHE, "data", None)
    monkeypatch.setitem(T._FX_RATES_CACHE, "data", None)

    def routes(entries):
        if entries is None:
            monkeypatch.delenv("FX_ROUTE_PEERS", raising=False)
        else:
            monkeypatch.setenv("FX_ROUTE_PEERS", json.dumps(entries))

    async def _base(teg_id, registry_id, **_):
        state["asked"].append((teg_id, registry_id))
        return f"https://{teg_id}.example:8443"

    async def _read(base, key):
        return state["reserve"].get(base, Decimal("100000"))

    async def _ccy(db, target_peer=None, trust_domain=None):
        return getattr(target_peer, "ccy", None)
    monkeypatch.setattr(T, "_resolve_dest_teg_mtls_base", _base)
    monkeypatch.setattr(T, "_fx_read_reserve", _read)
    monkeypatch.setattr(T, "_resolve_peer_currency", _ccy)
    state["routes"] = routes
    return state


class _DB:
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, *_a, **_k):
        return NS(scalars=lambda: NS(all=lambda: list(self.rows)))


def frame(name, ccy):
    return NS(name=name, ccy=ccy, peer_type="frame", status="ACTIVE", trust_domain=f"{name.lower().replace(' ', '-')}.test")


# ── the resolver ──────────────────────────────────────────────────────────────


def test_one_entry_or_none_is_todays_path_byte_for_byte(fx):
    for entries in (EU_SHAPE, None, []):
        fx["routes"](entries)
        assert T._fx_peer_teg_ids("ACU", "teg-layer-asia", "registry-asia") == ("teg-layer-asia", "registry-asia")
        # whatever is asked, one entry never refuses and never rewrites: the caller's own derivation stands
        assert T._fx_peer_teg_ids("XXX", "teg-layer-odd", "registry-odd") == ("teg-layer-odd", "registry-odd")
        assert T._fx_peer_teg_ids("", "", "") == ("", "")


def test_two_entries_route_each_currency_to_its_own_entry(fx):
    fx["routes"](R_SHAPE)
    assert T._fx_peer_teg_ids("SBXB", "teg-layer-sandbox-beta", "registry-sandbox-beta") == ("teg-layer-sbx-beta", "registry-sbx-beta")
    assert T._fx_peer_teg_ids("sbxa", "teg-layer-x", "registry-x") == ("teg-layer-sbx-alpha", "registry-sbx-alpha")
    fx["routes"]([{"currency": "SBXA", "registry_id": "registry-sandbox-alpha"}, {"currency": "SBXB", "registry_id": "sbx-beta"}])
    assert T._fx_peer_teg_ids("SBXA", "a", "b") == ("teg-layer-sandbox-alpha", "registry-sandbox-alpha")   # no teg_id: derived from it


def test_a_currency_no_entry_settles_is_refused_by_its_own_sentence(fx):
    fx["routes"](R_SHAPE)
    with pytest.raises(T.FxPeerNotPaired) as e:
        T._fx_peer_teg_ids("SBXR", "teg-layer-sandbox-r", "registry-sandbox-r")
    assert str(e.value) == "FX: this frame pairs FX with SBXA, SBXB; SBXR is not one of them"


# ── the readers ───────────────────────────────────────────────────────────────


def _keeper_anchor(rows, anchor):
    from agentvault_registry.background_tasks.fx_reserve_keeper import FxReserveKeeper
    return _run(FxReserveKeeper()._anchor_reserve(_DB(rows), anchor, "k"))


def test_the_keeper_reads_its_anchor_through_the_anchors_entry(fx):
    fx["routes"](R_SHAPE)
    rows = [frame("sbx-alpha", "SBXA"), frame("Sandbox Beta", "SBXB")]      # Sandbox R's two frame rows, as measured
    assert _keeper_anchor(rows, "SBXB") == Decimal("100000")
    assert fx["asked"] == [("teg-layer-sbx-beta", "registry-sbx-beta")], fx["asked"]


def test_the_keeper_with_one_entry_asks_the_row_name_ids_as_before(fx):
    fx["routes"](EU_SHAPE)
    _keeper_anchor([frame("asia", "ACU")], "ACU")
    assert fx["asked"] == [("teg-layer-asia", "registry-asia")]


def test_the_rates_reach_each_paired_frame_through_its_entry_and_skip_an_unpaired_one(fx, monkeypatch):
    monkeypatch.setenv("FRAME_CURRENCY", "SBXR")
    fx["routes"](R_SHAPE)
    rows = [frame("sbx-alpha", "SBXA"), frame("Sandbox Beta", "SBXB"), frame("Sandbox Gallery", "SBXG")]
    out = _run(_route(T.fx_rates_public)(request=None, db=_DB(rows)))
    assert out.get("available") is True and sorted(out.get("currencies") or []) == ["SBXA", "SBXB", "SBXR"], out
    peer_reads = [a for a in fx["asked"]]
    assert ("teg-layer-sbx-beta", "registry-sbx-beta") in peer_reads and ("teg-layer-sbx-alpha", "registry-sbx-alpha") in peer_reads
    assert not any("gallery" in a[0] for a in peer_reads), "a frame the list does not name is no pair: never read"


def test_the_rates_with_one_entry_ask_the_row_name_ids_as_before(fx, monkeypatch):
    monkeypatch.setenv("FRAME_CURRENCY", "ECU")
    fx["routes"](EU_SHAPE)
    out = _run(_route(T.fx_rates_public)(request=None, db=_DB([frame("asia", "ACU")])))
    assert out.get("available") is True, out
    assert fx["asked"] == [("teg-layer-asia", "registry-asia")]


def test_the_single_rate_takes_a_paired_counterpart_through_its_own_entry(fx, monkeypatch):
    monkeypatch.setenv("FRAME_CURRENCY", "SBXR")
    fx["routes"]([R_SHAPE[1], R_SHAPE[0]])                                    # the list's first entry is Beta's
    rows = [frame("Sandbox Gallery", "SBXG"), frame("sbx-alpha", "SBXA")]     # Gallery is not paired; Alpha is
    out = _run(_route(T.fx_rate_public)(request=None, db=_DB(rows)))
    assert out.get("available") is True and out.get("peer_currency") == "SBXA", out
    assert fx["asked"] == [("teg-layer-sbx-alpha", "registry-sbx-alpha")], "not FX_ROUTE_PEERS[0] (Beta's)"


def test_the_single_rate_with_one_entry_reads_that_entry_as_before(fx, monkeypatch):
    monkeypatch.setenv("FRAME_CURRENCY", "ECU")
    fx["routes"](EU_SHAPE)
    _run(_route(T.fx_rate_public)(request=None, db=_DB([frame("asia", "ACU")])))
    assert fx["asked"] == [("teg-layer-asia", "asia")]                        # FX_ROUTE_PEERS[0]'s ids, verbatim, as on V0679


class _LegReached(BaseException):
    """Raised by the first leg: the swap got past every check (a BaseException, so the swap's own handlers never take it)."""


@pytest.fixture
def swap(fx, monkeypatch):
    from agentvault_registry.services import federation_license_gate as flg

    async def _nobody(*a, **k):
        return None

    async def _leg(*a, **k):
        raise _LegReached()
    monkeypatch.setattr(flg, "quarantined_registry", _nobody, raising=False)
    monkeypatch.setattr(T, "_resolve_peer_fx_pool_pct", _nobody)
    monkeypatch.setattr(T, "_fx_breaker_check_and_update", _nobody)
    monkeypatch.setattr(T, "_fx_enforce_caps", lambda *a, **k: None)
    monkeypatch.setattr(T, "_fx_teg_move", _leg)
    monkeypatch.setattr(T, "_fx_move_until_known", _leg)

    def run(dest_ccy, teg_id, reg_id):
        req = T.CrossRegistryTransferRequest(receiver_did="did:theprotocol:sandbox-a.theprotocol.cloud:4260f5c6-61a8-41da-aecf-961bc13059d7", amount="5")
        agent = NS(did="did:theprotocol:sandbox-g.test:payer")
        try:
            return _run(T._fx_cross_currency_swap(xfer_req=req, current_agent=agent, sender_did=agent.did, target_teg_id=teg_id,
                                                  target_registry_id=reg_id, target_peer=NS(trust_domain="sandbox-x.test"),
                                                  source_currency="SBXG", dest_currency=dest_ccy, db=None))
        except HTTPException as e:
            return e
        except _LegReached as e:
            return e
    return run


def test_the_swap_to_an_unpaired_currency_is_refused_before_any_leg(fx, swap):
    fx["routes"](R_SHAPE)
    out = swap("SBXR", "teg-layer-sandbox-r", "registry-sandbox-r")
    assert isinstance(out, HTTPException) and out.status_code == 409, out
    assert out.detail.startswith("FX: this frame pairs FX with SBXA, SBXB; SBXR is not one of them") and "no funds moved" in out.detail
    assert fx["asked"] == []                                                    # not even the destination's TEG was asked


def test_the_swap_reaches_the_destination_through_its_entry(fx, swap):
    fx["routes"](R_SHAPE)
    swap("SBXA", "teg-layer-sandbox-alpha", "registry-sandbox-alpha")
    assert fx["asked"][:1] == [("teg-layer-sbx-alpha", "registry-sbx-alpha")], fx["asked"]


def test_the_swap_with_one_entry_asks_the_ids_it_was_given_as_before(fx, swap):
    fx["routes"](EU_SHAPE)
    swap("ACU", "asia-teg", "asia-registry")
    assert fx["asked"][:1] == [("asia-teg", "asia-registry")], fx["asked"]


def test_every_reader_asks_the_one_resolver():
    for fn in (T._fx_cross_currency_swap, T._fx_priced_reserve_base, T.fx_rate_public, T.fx_rates_public, T.fx_pool_admin):
        assert "_fx_peer_teg_ids(" in inspect.getsource(fn), fn.__name__
    for fn in (T.price_fx, T.fx_pool):
        src = inspect.getsource(fn)
        assert "_fx_priced_reserve_base(" in src and "peer_ccy)" in src, fn.__name__
    from agentvault_registry.background_tasks.fx_reserve_keeper import FxReserveKeeper
    assert "_fx_peer_teg_ids(" in inspect.getsource(FxReserveKeeper._anchor_reserve)
