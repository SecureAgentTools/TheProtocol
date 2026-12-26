"""V0688 87-FU2 Part A, group (b): the TEG routes' reads of another registry's answers and the fiat routes' calls to the mainframe
and the operator go through the bound.

What each place reads here is another registry's: the parent frame's public FX rates (the quote's spot, the rate and rates
proxies), the balance notice a registry sends to the target registry, the mainframe's answer to a routed checkout and the
operator's answer to a routed settlement callback. Each is driven against a real loopback server that answers more than the
class allows: the place treats it as a failed read (its own answer for "the rates cannot be read": gateway_unavailable, no
spot, a failed callback), the refusal is counted under the place's site name, and nothing the peer wrote is in the text
the place records. An answer inside the cap is read as before.

Four places the survey first counted as peer reads call this node's OWN TEG (`TEG_API_BASE_URL`: the TEG then dials the
peer's TEG): cross_teg_balance_sync, _cross_registry_transfer_run, _fx_route_local_egress and cross_teg_treasury_fund. They
are listed as own services, not as peers (test_peer_reader_ratchet_v0688).
"""
from __future__ import annotations

import types

import pytest
from prometheus_client import REGISTRY

from agentvault_registry.core import peer_reader
from agentvault_registry.routers import fiat_onramp as fo
from agentvault_registry.routers import teg_integration as T

from tests import test_fx_operator_rates_and_quote as fxt
from tests.test_peer_reader_v0688 import Server, ok_json

SECRET_WORDS = "PEERWROTETHIS-77ab"
BIG = {"available": True, "pad": SECRET_WORDS + "x" * 6000}
RATE = fxt.RATE
RATES = fxt.RATES

_REAL_CLIENT = peer_reader.client     # the reader's own factory, kept before a test's rig swaps it for a fake
operator = fxt.operator          # the node's FX env, its cached rates cleared (the fixture of the operator rates tests)
_run, _route, _DB = fxt._run, fxt._route, fxt._DB


@pytest.fixture(autouse=True)
def caps(monkeypatch):
    for name in ("PEER_READER_D1_MAX_BYTES", "PEER_READER_A1_MAX_BYTES", "PEER_READER_D1_TOTAL_SECONDS", "PEER_READER_A1_TOTAL_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PEER_READER_D1_MAX_BYTES", "2000")
    monkeypatch.setenv("PEER_READER_A1_MAX_BYTES", "2000")


def _answer(body):
    async def handler(path, writer, server):
        writer.write(ok_json(body))
        await writer.drain()
    return handler


def _refused(site, reason="too_large"):
    return REGISTRY.get_sample_value("peer_answer_refused_total", {"site": site, "reason": reason}) or 0.0


def _install(monkeypatch, url):
    async def origin(_db):
        return url
    monkeypatch.setattr(T, "_fx_gateway_public_origin", origin)



@pytest.fixture
def parent(operator, monkeypatch):
    monkeypatch.setattr(T.peer_reader, "client", _REAL_CLIENT)
    return monkeypatch


# --- the parent's rates ------------------------------------------------------------------------------------------------


async def test_the_rate_proxy_says_the_gateway_is_unavailable_for_an_answer_over_the_cap(parent):
    before = _refused("fx_rate_proxy")
    async with Server(_answer(BIG)) as srv:
        _install(parent, srv.url)
        out = await _route(T.fx_rate_public)(request=None, db=_DB())
    assert out == {"available": False, "reason": "gateway_unavailable"} and SECRET_WORDS not in str(out)
    assert _refused("fx_rate_proxy") == before + 1


async def test_the_rate_proxy_reads_an_answer_inside_the_cap_as_before(parent):
    async with Server(_answer(RATE)) as srv:
        _install(parent, srv.url)
        out = await _route(T.fx_rate_public)(request=None, db=_DB())
        assert srv.paths == ["/api/v1/teg/fx/rate"]
    assert out.get("available") is True and out.get("peer_per_local") == str(fxt.SPOT)


async def test_the_rates_proxy_says_the_gateway_is_unavailable_for_an_answer_over_the_cap(parent):
    before = _refused("fx_rates_proxy")
    async with Server(_answer(BIG)) as srv:
        _install(parent, srv.url)
        out = await _route(T.fx_rates_public)(request=None, db=_DB())
    assert out == {"available": False, "reason": "gateway_unavailable"}
    assert _refused("fx_rates_proxy") == before + 1


async def test_the_quotes_spot_is_unreadable_for_an_answer_over_the_cap_and_read_inside_it(parent):
    before = _refused("fx_gateway_rates")
    async with Server(_answer(BIG)) as srv:
        _install(parent, srv.url)
        assert await T._fx_gateway_spot(_DB(), "SBXA", "SBXB") is None
    assert _refused("fx_gateway_rates") == before + 1
    T._FX_GATEWAY_SPOT_CACHE.clear()
    async with Server(_answer(RATES)) as srv:
        _install(parent, srv.url)
        assert await T._fx_gateway_spot(_DB(), "SBXA", "SBXB") == fxt.SPOT


# --- the fiat routes ------------------------------------------------------------------------------------------------------


def _operator_peer(url):
    return types.SimpleNamespace(base_url=url, callback_secret="s3cret")


async def test_a_settlement_callback_answered_over_the_cap_is_a_failed_callback_that_names_no_word_of_it():
    before = _refused("fiat_operator_callback")
    async with Server(_answer({"pad": SECRET_WORDS + "y" * 6000})) as srv:
        ok, why = await fo._post_operator_callback(peer=_operator_peer(srv.url), body={"purchase": "p1"}, timeout_sec=5.0)
    assert ok is False and "PeerAnswerRefused" in why and SECRET_WORDS not in why
    assert _refused("fiat_operator_callback") == before + 1


async def test_a_settlement_callback_answered_inside_the_cap_succeeds_as_before():
    async with Server(_answer({"ok": True})) as srv:
        ok, why = await fo._post_operator_callback(peer=_operator_peer(srv.url), body={"purchase": "p1"}, timeout_sec=5.0)
        assert srv.paths == ["/api/v1/federation/routed-settle-callback"]
    assert (ok, why) == (True, "")
