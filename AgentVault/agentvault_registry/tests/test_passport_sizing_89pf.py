"""89-PF: a passport buy sends the amount whose ARRIVAL covers the order (no database).

The buyer's registry funds the venue's gateway with one send and the receiving TEG takes its cross-registry fee out of what arrives. Until
now the send was the order's amount times a buffer: exactly the amount when the buffer was 0 (credited 0.5 % short, the order never
opened under F8), 3 % over by default (0.5 % of it fee, the rest left at the gateway). Pinned here, each piece alone:

  golden      the fee of a table of amounts, the same literals the TEG's own test holds (agentvault_teg_layer_mvp/tests/test_cross_fee_rule_89pf.py)
  rule        a stated rule is read only inside its bounds (rate 0 to 20 percent, 0 to 12 places, a named rounding); anything else is no rule
  grid        for 20,000 seeded amounts the send covers the order and one quantum less does not, and the credit is exactly the amount
  other rule  a different rate or rounding changes the send (nothing is written in the code as a figure)
  quote       the cross-currency search: a linear quote, a pool's convex quote, a quote that fails, one that never covers, at most 3 quotes
  route       POST /passport/orders in the three modes: off sends today's amount and nothing new (no sizing, no payer key, no rule read);
              shadow sends today's amount and counts what it would send; enforce sends the sized amount, refuses with a reason (and tells the
              venue) when none can be sized, and a walletless buyer's relay names its holder only while the switch is not off
"""
from __future__ import annotations

import random
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import exchange as ex
from agentvault_registry.services import exchange_passport as ep
from agentvault_registry.services import passport_sizing as ps

# (amount, fee) at 0.5 % and 6 places, half even: THE SAME ROWS ARE IN agentvault_teg_layer_mvp/tests/test_cross_fee_rule_89pf.py
GOLDEN = (
    ("12", "0.060000"),
    ("12.060302", "0.060302"),
    ("0.335008", "0.001675"),
    ("100.502513", "0.502513"),
    ("1240.771750", "6.203859"),
    ("0.000001", "0.000000"),
    ("999999999.999999", "5000000.000000"),
    ("7.537688", "0.037688"),
    ("0.0001", "0.000000"),
    ("0.0003", "0.000002"),
    ("0.0005", "0.000002"),
    ("0.0007", "0.000004"),
    ("0.333333", "0.001667"),
    ("1234.567891", "6.172839"),
)
RULE = {"rate_pct": "0.5", "places": 6, "rounding": "ROUND_HALF_EVEN"}
Q = Decimal("0.000001")


def D(x) -> Decimal:
    return Decimal(str(x))


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("AGORA_PASSPORT_FUNDING_MODE", raising=False)
    ep._UNKNOWN_FUNDING_MODES.clear()


# ── golden and the rule ───────────────────────────────────────────────────────
def test_the_fee_of_the_golden_table():
    rule = ps.parse_fee_rule(RULE)
    for amount, fee in GOLDEN:
        assert ps.receiver_fee(D(amount), rule) == D(fee), amount


@pytest.mark.parametrize("raw", [
    None, "0.5", [], {}, {"rate_pct": "0.5"}, {"rate_pct": "0.5", "places": 6},
    {"rate_pct": "-0.1", "places": 6, "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "20.01", "places": 6, "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "NaN", "places": 6, "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "Infinity", "places": 6, "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "abc", "places": 6, "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "0.5", "places": 13, "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "0.5", "places": -1, "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "0.5", "places": True, "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "0.5", "places": "6", "rounding": "ROUND_HALF_EVEN"},
    {"rate_pct": "0.5", "places": 6, "rounding": "ROUND_05UP"},
    {"rate_pct": "0.5", "places": 6, "rounding": "half_even"},
    {"rate_pct": "0.5", "places": 6, "rounding": 3},
])
def test_a_stated_rule_outside_the_bounds_is_no_rule(raw):
    assert ps.parse_fee_rule(raw) is None
    plan = ps.plan_same_currency(D("12"), raw, D("12.36"))
    assert plan.amount is None and plan.verdict == "unknown" and plan.reason


def test_the_edges_of_the_bounds_are_rules():
    assert ps.parse_fee_rule({"rate_pct": "0", "places": 0, "rounding": "ROUND_DOWN"}) is not None
    assert ps.parse_fee_rule({"rate_pct": "20", "places": 12, "rounding": "ROUND_CEILING"}) is not None
    assert ps.same_currency_send(D("12"), ps.parse_fee_rule({"rate_pct": "0", "places": 6, "rounding": "ROUND_DOWN"})) == D("12")


# ── the amount to send, same currency ─────────────────────────────────────────
def test_the_worked_examples():
    rule = ps.parse_fee_rule(RULE)
    for need, send, fee in (("12", "12.060302", "0.060302"), ("0.333333", "0.335008", "0.001675"), ("100", "100.502513", "0.502513"),
                            ("1234.567891", "1240.771750", "6.203859")):
        got = ps.same_currency_send(D(need), rule)
        assert got == D(send), (need, got)
        assert ps.receiver_fee(got, rule) == D(fee)
        assert ps.credited(got, rule) == D(need)


def test_what_the_route_sent_before_was_short_at_buffer_0_and_left_a_surplus_at_the_default():
    rule = ps.parse_fee_rule(RULE)
    assert ps.credited(D("12"), rule) == D("11.940000")                      # buffer 0: credited 0.06 short
    assert ps.credited(D("12.36"), rule) == D("12.298200")                   # buffer 3: 0.2982 left at the gateway


def test_the_send_covers_the_order_and_is_the_least_one_over_a_seeded_grid():
    rule = ps.parse_fee_rule(RULE)
    rnd = random.Random(8901)
    for _ in range(20000):
        places = rnd.randint(0, 6)
        need = (Decimal(rnd.randint(1, 10 ** rnd.randint(1, 12))) / (10 ** places)).quantize(Q)
        if need <= 0:
            continue
        send = ps.same_currency_send(need, rule)
        assert send is not None, need
        assert ps.credited(send, rule) == need, (need, send)                 # covers, with no surplus
        assert ps.credited(send - Q, rule) < need, (need, send)              # one quantum less is short


@pytest.mark.parametrize("rate,rounding", [("0.5", "ROUND_HALF_EVEN"), ("0.5", "ROUND_UP"), ("0.5", "ROUND_DOWN"), ("1.5", "ROUND_HALF_UP"),
                                           ("0.25", "ROUND_CEILING"), ("7", "ROUND_FLOOR"), ("20", "ROUND_HALF_DOWN")])
def test_any_stated_rule_is_sized_against_and_covers(rate, rounding):
    rule = ps.parse_fee_rule({"rate_pct": rate, "places": 6, "rounding": rounding})
    rnd = random.Random(5)
    for _ in range(2000):
        need = (Decimal(rnd.randint(1, 10 ** 9)) / 10 ** rnd.randint(0, 6)).quantize(Q)
        if need <= 0:
            continue
        send = ps.same_currency_send(need, rule)
        assert send is not None and ps.credited(send, rule) >= need and ps.credited(send - Q, rule) < need, (rate, rounding, need, send)


def test_a_different_rate_or_rounding_changes_the_send():
    base = ps.same_currency_send(D("100"), ps.parse_fee_rule(RULE))
    assert base == D("100.502513")
    assert ps.same_currency_send(D("100"), ps.parse_fee_rule({**RULE, "rate_pct": "1.5"})) == D("101.522843")
    assert ps.same_currency_send(D("100"), ps.parse_fee_rule({**RULE, "rate_pct": "0"})) == D("100")
    even, up = ps.parse_fee_rule(RULE), ps.parse_fee_rule({**RULE, "rounding": "ROUND_UP"})
    rnd = random.Random(3)
    needs = [(Decimal(rnd.randint(1, 10 ** 8)) / 10 ** 4).quantize(Q) for _ in range(3000)]
    sends = [(ps.same_currency_send(n, even), ps.same_currency_send(n, up)) for n in needs]
    assert all(u >= e for e, u in sends) and any(u > e for e, u in sends)    # rounding the fee up takes more of the send, never less
    assert ps.same_currency_send(D("2"), ps.parse_fee_rule({**RULE, "places": 2})) == D("2.01")


@pytest.mark.parametrize("need", ["0", "-1", "NaN", "Infinity"])
def test_a_need_that_is_not_a_positive_number_sizes_nothing(need):
    assert ps.same_currency_send(D(need), ps.parse_fee_rule(RULE)) is None


def test_the_plan_names_whether_today_s_amount_covers():
    covers = ps.plan_same_currency(D("12"), RULE, D("12.36"))
    short = ps.plan_same_currency(D("12"), RULE, D("12"))
    assert (covers.amount, covers.verdict) == (D("12.060302"), "covers")
    assert (short.amount, short.verdict) == (D("12.060302"), "short")


# ── the cross-currency search ─────────────────────────────────────────────────
def linear(rate, fee_pct="0.5", delivery_pct="0.5"):
    """A quote of a fixed rate: home units in, venue units out, net of an FX fee and a delivery fee (the shape of /teg/fx/quote)."""
    calls = []

    async def quote(amount):
        calls.append(amount)
        gross = (amount / D(rate)).quantize(Q)
        out = gross - (gross * D(fee_pct) / 100).quantize(Q)
        return out - (out * D(delivery_pct) / 100).quantize(Q)
    quote.calls = calls
    return quote


def pool(x_in, y_out, fee_pct="0.3"):
    """A constant-product pool: the more it is asked to convert, the worse the price (a convex cost)."""
    calls = []

    async def quote(amount):
        calls.append(amount)
        gross = (y_out * amount / (x_in + amount)).quantize(Q)
        return gross - (gross * D(fee_pct) / 100).quantize(Q)
    quote.calls = calls
    return quote


@pytest.mark.asyncio
async def test_a_linear_quote_settles_and_covers_with_a_small_surplus():
    q = linear("1.25")
    target = D("100") * D("1.03")
    got = await ps.quoted_send(target, D("128.75"), q)
    assert got.amount is not None and got.quotes <= 3 and len(q.calls) <= 3
    assert await q(got.amount) >= target
    assert got.amount < D("131")                       # the surplus stays small (second order), far below today's 3 percent of padding on the fee
    assert got.probe_out == await q(D("128.75"))
    assert got.probe_out < target                      # today's amount arrives short of the target


@pytest.mark.asyncio
async def test_a_pools_convex_price_settles_in_three_quotes_or_fewer():
    for size in ("100", "1000", "10000"):
        q = pool(D("1000000"), D("800000"))
        target = D(size) * D("1.03")
        got = await ps.quoted_send(target, (target / D("0.8")).quantize(Q), q)
        assert got.amount is not None, size
        assert len(q.calls) <= 3
        assert await q(got.amount) >= target


@pytest.mark.asyncio
async def test_a_probe_that_already_covers_is_scaled_down_when_a_quote_is_left():
    q = linear("1.25")
    target = D("100")
    got = await ps.quoted_send(target, D("200"), q)
    assert got.amount is not None and got.amount < D("200") and await q(got.amount) >= target
    assert got.probe_out >= target


@pytest.mark.asyncio
async def test_a_quote_that_fails_sizes_nothing():
    async def failing(amount):
        return None
    got = await ps.quoted_send(D("100"), D("125"), failing)
    assert got.amount is None and got.probe_out is None and got.quotes == 1
    plan = await ps.plan_cross_currency(D("100"), 3, D("128.75"), failing)
    assert plan.amount is None and plan.verdict == "unknown" and "FX price" in plan.reason


@pytest.mark.asyncio
async def test_a_quote_that_never_covers_stops_at_three_and_sizes_nothing():
    calls = []

    async def stuck(amount):
        calls.append(amount)
        return D("50")
    got = await ps.quoted_send(D("100"), D("125"), stuck)
    assert got.amount is None and len(calls) == 3 and got.quotes == 3
    assert len(set(calls)) == 3                                # every ask is a different amount


@pytest.mark.asyncio
async def test_a_quote_of_nonsense_sizes_nothing():
    for bad in (D("0"), D("-1"), D("NaN"), D("Infinity")):
        async def q(amount, bad=bad):
            return bad
        assert (await ps.quoted_send(D("100"), D("125"), q)).amount is None


@pytest.mark.asyncio
async def test_the_buffer_moves_the_target_and_so_the_send():
    q = linear("1.25")
    low = await ps.plan_cross_currency(D("100"), 0, D("125"), q)
    high = await ps.plan_cross_currency(D("100"), 10, D("125"), q)
    assert low.amount is not None and high.amount is not None and high.amount > low.amount
    assert await q(low.amount) >= D("100")


# ── the route, in the three modes ──────────────────────────────────────────────
BUYER = "did:theprotocol:rosa.example:buyer-1"
HOLDER = "did:theprotocol:rosa.example:holder-1"
GATEWAY = "did:theprotocol:eu.example:gw"
ORDER = "11111111-2222-3333-4444-555555555555"


class _Resp:
    def __init__(self, code, payload):
        self.status_code, self._p, self.text = code, payload, str(payload)

    def json(self):
        return self._p


def _fakes(monkeypatch, *, required="12", venue_ccy="AVT", rule=RULE, holder=None, send_code=200, quote=None, send_body=None,
           approved=()):
    """The collaborators of the route, replaced; returns what they were asked."""
    seen = SimpleNamespace(relay=None, sends=[], quotes=[], notices=[], rates=0, approval_reads=[])
    venue = {"order_id": ORDER, "required_amount": required, "currency": venue_ccy, "gateway_did": GATEWAY, "gateway_card": None}
    if rule is not None:
        venue["receive_fee_rule"] = rule

    async def peer_request(db, name, method, path, payload=None, **kw):
        if path.endswith("/agora-order"):
            seen.relay = dict(payload)
            return 200, dict(venue)
        seen.notices.append(dict(payload))
        return 200, {}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            seen.rates += 1
            return _Resp(200, {"pairs": [{"a": "AVT", "b": "BVT", "a_per_b": "1.25", "b_per_a": "0.8"}]})

        async def post(self, url, json=None, headers=None, **k):
            if url.endswith("/teg/send"):
                seen.sends.append(dict(json))
                return _Resp(send_code, {"transfer_id": "t-1"} if send_code == 200 else send_body or {"detail": "refused"})
            raise AssertionError(url)   # 89-LH: the quote is not asked over HTTP with the buyer's headers

    async def price(db, receiver_did, amount, actor_did):
        seen.quotes.append({"receiver_did": receiver_did, "amount": amount})
        assert actor_did == BUYER, "the quote is the buyer's"
        return SimpleNamespace(amount_out=str(await (quote or linear("1.25"))(D(amount))))

    async def noop(*a, **k):
        return None

    async def devcard(*a, **k):
        return {"card": "x"}

    async def purse(db, agent, request, record=True):
        assert record is False, "the route asks who pays without writing the attribution a second time"
        return (SimpleNamespace(did=holder), holder) if holder else (agent, agent.did)

    async def approvals(agent_did, counterparty_did, currency, limit=3):
        seen.approval_reads.append((agent_did, counterparty_did, currency))
        return list(approved)

    import httpx
    from agentvault_registry.routers import dev_card, teg_integration
    from agentvault_registry.services import spawn_anchor, spend_approvals
    monkeypatch.setattr(teg_integration, "price_fx", price)
    monkeypatch.setattr(spend_approvals, "approved_amounts", approvals)
    monkeypatch.setattr(ep, "peer_request", peer_request)
    monkeypatch.setattr(ep, "assert_carried", noop)
    monkeypatch.setattr(ex, "enforce_agent_spend", noop)
    monkeypatch.setattr(ex, "_passport_enabled", lambda: True)
    monkeypatch.setattr(dev_card, "build_signed_devcard", devcard)
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", purse)
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.setenv("FRAME_CURRENCY", "AVT")
    return seen


async def _buy(fx_buffer_pct=3):
    body = ex.PassportOrderRequest(venue_registry="venue", listing="L", qty=1, price="12", fx_buffer_pct=fx_buffer_pct)
    request = SimpleNamespace(headers={"authorization": "Bearer t"}, state=SimpleNamespace())
    agent = SimpleNamespace(did=BUYER)
    fn = ex.passport_place_order.__wrapped__
    return await fn(body, request, agent, None)


def _counted(mode, verdict):
    return ep._SIZING.labels(mode, verdict)._value.get()


@pytest.mark.asyncio
async def test_off_sends_todays_amount_and_nothing_new(monkeypatch):
    seen = _fakes(monkeypatch, holder=HOLDER)
    before = _counted("off", "covers"), _counted("shadow", "short"), _counted("enforce", "short")
    out = await _buy()
    assert seen.sends[0]["amount"] == "12.360000000000000000"            # required x 1.03, as the route has always sent
    assert "payer_did" not in seen.relay and set(seen.relay) == {"agent_did", "listing", "side", "qty", "price", "dev_card"}
    assert seen.quotes == [] and "funding_sizing" not in out
    assert before == (_counted("off", "covers"), _counted("shadow", "short"), _counted("enforce", "short"))


@pytest.mark.asyncio
async def test_off_with_the_buffer_at_0_sends_exactly_the_order(monkeypatch):
    seen = _fakes(monkeypatch)
    await _buy(fx_buffer_pct=0)
    assert seen.sends[0]["amount"] == "12.000000000000000000"


@pytest.mark.asyncio
async def test_shadow_sends_todays_amount_counts_what_it_would_send_and_names_the_holder(monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    seen = _fakes(monkeypatch, holder=HOLDER)
    short_before = _counted("shadow", "short")
    out = await _buy(fx_buffer_pct=0)
    assert seen.sends[0]["amount"] == "12.000000000000000000"            # still today's, which arrives 0.06 short
    assert out["funding_sizing"] == {"mode": "shadow", "verdict": "short"}
    assert _counted("shadow", "short") == short_before + 1
    assert seen.relay["payer_did"] == HOLDER
    covers_before = _counted("shadow", "covers")
    await _buy(fx_buffer_pct=3)
    assert _counted("shadow", "covers") == covers_before + 1             # the default buffer already covers a same-currency fee


@pytest.mark.asyncio
async def test_shadow_with_no_rule_stated_sends_todays_amount_and_counts_unknown(monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    seen = _fakes(monkeypatch, rule=None)
    before = _counted("shadow", "unknown")
    out = await _buy()
    assert seen.sends[0]["amount"] == "12.360000000000000000" and out["funding_sizing"]["verdict"] == "unknown"
    assert _counted("shadow", "unknown") == before + 1


@pytest.mark.asyncio
async def test_enforce_sends_the_sized_amount_whatever_the_buffer(monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")
    seen = _fakes(monkeypatch)
    for buffer in (0, 3, 15):
        out = await _buy(fx_buffer_pct=buffer)
        assert out["sent_amount"] == "12.060302000000000000"
    assert [x["amount"] for x in seen.sends] == ["12.060302000000000000"] * 3
    assert seen.notices[-1].get("sent_amount") == "12.060302000000000000"
    assert "payer_did" not in seen.relay                                 # an agent that pays for itself names nobody


@pytest.mark.asyncio
async def test_enforce_with_no_rule_sends_nothing_says_why_and_tells_the_venue(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")
    seen = _fakes(monkeypatch, rule=None)
    with pytest.raises(HTTPException) as e:
        await _buy()
    assert e.value.status_code == 502 and "no funding amount could be sized" in e.value.detail and "fee" in e.value.detail
    assert seen.sends == []
    assert seen.notices and seen.notices[-1]["failed"] is True and seen.notices[-1]["order_id"] == ORDER and "sized" in seen.notices[-1]["note"]


@pytest.mark.asyncio
async def test_enforce_with_a_rule_out_of_bounds_sends_nothing(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")
    seen = _fakes(monkeypatch, rule={"rate_pct": "99", "places": 6, "rounding": "ROUND_HALF_EVEN"})
    with pytest.raises(HTTPException):
        await _buy()
    assert seen.sends == []


@pytest.mark.asyncio
async def test_enforce_cross_currency_asks_the_quote_and_sends_a_covering_amount(monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")
    q = linear("1.25")
    seen = _fakes(monkeypatch, required="100", venue_ccy="BVT", rule=None, quote=q)
    out = await _buy(fx_buffer_pct=3)
    sent = D(seen.sends[0]["amount"])
    assert await q(sent) >= D("103") and 1 <= len(seen.quotes) <= 3
    assert out["funding_sizing"]["mode"] == "enforce" and sent > D("128.75")     # today's amount arrives short of 103: this one does not


@pytest.mark.asyncio
async def test_enforce_cross_currency_with_no_quote_sends_nothing(monkeypatch):
    from fastapi import HTTPException

    async def none(amount):
        return None
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")
    seen = _fakes(monkeypatch, required="100", venue_ccy="BVT", rule=None, quote=none)
    with pytest.raises(HTTPException) as e:
        await _buy()
    assert e.value.status_code == 502 and "FX price" in e.value.detail and seen.sends == [] and seen.notices[-1]["failed"] is True


@pytest.mark.asyncio
async def test_a_walletless_buyers_relay_names_its_holder_in_shadow_and_enforce_only(monkeypatch):
    for mode, named in (("shadow", True), ("enforce", True)):
        monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", mode)
        seen = _fakes(monkeypatch, holder=HOLDER)
        await _buy()
        assert (seen.relay.get("payer_did") == HOLDER) is named, mode
    monkeypatch.delenv("AGORA_PASSPORT_FUNDING_MODE")
    seen = _fakes(monkeypatch, holder=HOLDER)
    await _buy()
    assert "payer_did" not in seen.relay


@pytest.mark.asyncio
async def test_a_buy_is_asked_about_once_by_its_funding_send_and_a_refusal_there_cancels_the_order(monkeypatch):
    """89-LH: the order's own question used up an approval or a count before the send asked again, in the venue's unit."""
    why = "Agent spend policy violation: counterparty_not_allowed"
    seen = _fakes(monkeypatch, send_code=403, send_body={"detail": {"smart_send_method": "async", "via": "/x", "inner": why}})
    asked = []

    async def gate(*a, **k):
        asked.append(a)
    monkeypatch.setattr(ex, "enforce_agent_spend", gate)
    with pytest.raises(HTTPException) as e:
        await _buy()
    assert (e.value.status_code, e.value.detail) == (403, why), (e.value.status_code, e.value.detail)
    assert not asked, "the send is what asks"
    assert [n["order_id"] for n in seen.notices] == [ORDER], seen.notices


@pytest.mark.asyncio
@pytest.mark.parametrize("rate_at_the_second_press,sends_the_approved_amount", [
    ("1.25", True),    # nothing moved
    ("1.26", True),    # a little dearer: the buffer still covers the order
    ("1.24", True),    # a little cheaper: within the buffer above the new sizing
    ("1.35", False),   # much dearer: the approved amount no longer covers the order
    ("1.15", False),   # much cheaper: it is more than the buffer above the new sizing
])
async def test_the_second_press_sends_the_approved_amount_while_the_rate_stays_close(monkeypatch, rate_at_the_second_press,
                                                                                     sends_the_approved_amount):
    """89-LH: the first press parks an ask for exactly what it would send; the approval is used only by that amount."""
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")
    first = _fakes(monkeypatch, venue_ccy="BVT", quote=linear("1.25"))
    await _buy()
    approved = D(first.sends[0]["amount"])
    second = _fakes(monkeypatch, venue_ccy="BVT", quote=linear(rate_at_the_second_press), approved=(approved,))
    await _buy()
    assert (D(second.sends[0]["amount"]) == approved) is sends_the_approved_amount, second.sends
    assert second.approval_reads == [(BUYER, GATEWAY, "AVT")]


@pytest.mark.asyncio
async def test_a_buy_in_the_home_unit_asks_for_no_approved_amount(monkeypatch):
    seen = _fakes(monkeypatch, approved=(D("15"),))
    await _buy()
    assert seen.approval_reads == [] and seen.sends[0]["amount"] == "12.360000000000000000"

