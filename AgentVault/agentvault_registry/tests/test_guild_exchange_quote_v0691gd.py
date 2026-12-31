"""90-GD point 2: the quote a bidder of another registry reads is priced by the function the payment prices with, and it travels on the
one-task read.

The case that was measured: a bounty of 6, the Guild's 2.5 %, a pool that gives about 0.9877 for one, 0.5 % for the exchange: 5.749
arrived, and the bid sheet had said "about 5.9". Pinned: the quote's rate and fee give the payment's own number; a registry that settles
in the same unit, a node that cannot price, and a price that cannot be read give no object; the home hands the object on, and only that.
"""
import types
from decimal import Decimal

import pytest

from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import guild_cross_root as gcr

pytestmark = pytest.mark.asyncio

PEER = types.SimpleNamespace(name="sbx-beta", peer_type="frame", licence_state=None, base_url="https://beta.example.org")
PAYOUT = Decimal("5.85")                    # 6 less 2.5 %


def _pool(monkeypatch, *, dest="SBXB", local_reserve=Decimal("100000"), dest_reserve=Decimal("98779"), dest_fails=None):
    for k, v in (("FX_ENABLED", "true"), ("FX_RATE_MODE", "pool"), ("FRAME_CURRENCY", "SBXA"), ("TEG_API_BASE_URL", "http://here")):
        monkeypatch.setenv(k, v)
    for k in ("FX_FEE_PCT", "FX_ROUTE_ENABLED", "FX_SIZE_CAP_SBXA", "FX_SLIPPAGE_MAX"):
        monkeypatch.delenv(k, raising=False)

    async def _ccy(db, target_peer=None):
        return dest

    async def _pct(db, target_peer=None):
        return None

    async def _base(teg_id, registry_id, leaf_gd, ccy="", **_):
        return "http://there"

    async def _read(base, key):
        if base == "http://there" and dest_fails:
            raise dest_fails
        return local_reserve if base == "http://here" else dest_reserve
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(ti, "_resolve_peer_fx_pool_pct", _pct)
    monkeypatch.setattr(ti, "_fx_priced_reserve_base", _base)
    monkeypatch.setattr(ti, "_fx_read_reserve", _read)


async def test_the_quote_and_the_payment_come_to_the_same_number(monkeypatch):
    _pool(monkeypatch)
    quote = await ti.fx_quote_for_peer(None, peer=PEER, amount=PAYOUT, actor_did="spiffe://beta/registry")
    paid = await ti._fx_price(None, amount_in=PAYOUT, source_currency="SBXA", dest_currency="SBXB", target_peer=PEER,
                              local_teg_base="http://here", dest_teg_base="http://there", admin_key="", dest_key="", breaker=False)
    assert quote["currency"] == "SBXB" and quote["fee_pct"] == "0.5" and quote["delivery_pct"] == "0"
    sheet = PAYOUT * Decimal(quote["rate"]) * (1 - Decimal(quote["fee_pct"]) / 100)     # what the bid sheet computes from it
    assert abs(sheet - paid.net) < Decimal("0.000005"), (sheet, paid.net)
    assert paid.net.quantize(Decimal("0.001")) == Decimal("5.749"), "control: the measured case"


async def test_no_object_where_there_is_nothing_to_say(monkeypatch):
    _pool(monkeypatch, dest="SBXA")
    assert await ti.fx_quote_for_peer(None, peer=PEER, amount=PAYOUT, actor_did="x") is None     # the same unit
    _pool(monkeypatch)
    assert await ti.fx_quote_for_peer(None, peer=PEER, amount=Decimal("0"), actor_did="x") is None
    monkeypatch.setenv("FX_ENABLED", "false")                                                    # a leaf converts at its parent
    assert await ti.fx_quote_for_peer(None, peer=PEER, amount=PAYOUT, actor_did="x") is None


async def test_the_home_hands_the_quote_on_and_only_its_four_facts():
    told = {"id": "gwo_1", "title": "t", "exchange": {"currency": "SBXB", "rate": "0.9877", "fee_pct": "0.5", "delivery_pct": "0", "reserve": "98779"}}
    out = gcr.their_order(told)
    assert out["exchange"] == {"currency": "SBXB", "rate": "0.9877", "fee_pct": "0.5", "delivery_pct": "0"}
    assert "exchange" not in gcr.their_order({"id": "gwo_1", "title": "t"}), "an older host sends none"
    assert "exchange" not in gcr.their_order({"id": "gwo_1", "exchange": "lots"})


async def test_the_host_quotes_an_open_order_for_its_payout_and_never_fails_the_read(monkeypatch):
    from agentvault_registry.routers import guild as G
    partner = types.SimpleNamespace(trust_domain="partner.example.org")
    asked = []

    async def _quote(db, *, peer, amount, actor_did, partner_td):
        asked.append((amount, partner_td))
        return {"currency": "SBXB"}
    monkeypatch.setattr(ti, "fx_quote_for_peer", _quote)
    order = {"id": "gwo_1", "status": "open", "bounty": "6", "fee_bps": 250}
    assert await G._exchange_for_caller(None, order, "spiffe://p/registry", partner) == {"currency": "SBXB"}
    assert asked == [(PAYOUT, "partner.example.org")], "what the worker would be paid, not the bounty"
    assert await G._exchange_for_caller(None, {**order, "status": "awarded"}, "spiffe://p/registry", partner) is None

    async def _no(db, **kw):
        raise RuntimeError("no pool")
    monkeypatch.setattr(ti, "fx_quote_for_peer", _no)
    rolled = []

    async def _rollback():
        rolled.append(True)
    assert await G._exchange_for_caller(types.SimpleNamespace(rollback=_rollback), order, "spiffe://p/registry", partner) is None
    assert rolled, "the read goes on in a clean session"
