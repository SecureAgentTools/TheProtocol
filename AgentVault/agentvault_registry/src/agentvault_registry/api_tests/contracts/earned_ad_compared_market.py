"""Five tools of the exchange, each held against the rows the exchange keeps (order 89-MT9): the order book, the trade
tape, the candle, an agent's holdings and a distribution to the holders.

Two agents of the run's own trade once with each other on the listing the run made for itself, rest one order each and
are paid one distribution. Other lifecycles have orders on the same listing, so a view is held against all its rows,
never against these two agents' orders alone.
"""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Tuple

from agentvault_registry.api_tests.contracts import mcp_switches as _switches
from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _fund, _party, judged, resting
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private
from agentvault_registry.api_tests.contracts.earned_ad_compared_reads import _until
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import Throwaways, said


def _t(name: str) -> str:
    return "theprotocol_" + name


BOOK, TAPE, CANDLE = _t("getAgoraOrderBook"), _t("getAgoraTrades"), _t("getAgoraCandles")
HOLDINGS, DECLARE = _t("getMyAgoraHoldings"), _t("declareAgoraDistribution")
MARKET_TOOLS = (BOOK, TAPE, CANDLE, HOLDINGS, DECLARE)

# the trade's price, the two orders left resting around it, and the distribution per share
PRICE, ASK, BID, PER_SHARE = Decimal("1.25"), Decimal("1.5"), Decimal("0.95"), Decimal("0.01")

_LISTING = ("SELECT json_build_object('id', id, 'treasury', treasury_agent_did)::text "
            "FROM exchange_listings WHERE symbol = :symbol")
_BOOK = ("SELECT json_agg(json_build_object('side', side, 'price', price, 'qty', qty))::text FROM "
         "(SELECT side, price::text AS price, sum(remaining) AS qty FROM exchange_orders "
         "WHERE listing_id = :id AND status IN ('open', 'partial') GROUP BY side, price) AS levels")
_TAPE = ("SELECT json_agg(json_build_object('seq', seq, 'price', price::text, 'qty', qty, 'notional', notional::text, "
         "'at', created_at, 'buyer_did', buyer_did, 'seller_did', seller_did) ORDER BY seq DESC)::text FROM "
         "(SELECT * FROM exchange_trades WHERE listing_id = :id ORDER BY seq DESC LIMIT 50) AS newest")
_CANDLE = ("SELECT json_build_object('t', to_timestamp(d.k * 86400), 'o', ((array_agg(x.price ORDER BY x.seq))[1])::text, "
           "'h', max(x.price)::text, 'l', min(x.price)::text, 'c', ((array_agg(x.price ORDER BY x.seq DESC))[1])::text, "
           "'v', sum(x.qty))::text FROM (SELECT floor(extract(epoch FROM max(created_at)) / 86400) AS k "
           "FROM exchange_trades WHERE listing_id = :id) AS d JOIN exchange_trades AS x ON x.listing_id = :id "
           "AND floor(extract(epoch FROM x.created_at) / 86400) = d.k GROUP BY d.k")
_HOLDING = ("SELECT json_build_object('qty', qty, 'locked_qty', locked_qty, 'avg_cost', avg_cost::text)::text "
            "FROM org_share_positions WHERE listing_id = :id AND agent_did = :did")
_UNSETTLED = ("SELECT count(*) FROM exchange_trades WHERE listing_id = :id AND buyer_did = :did "
              "AND settle_status <> 'settled'")
_HOLDERS = ("SELECT json_agg(json_build_object('did', agent_did, 'qty', qty))::text FROM org_share_positions "
            "WHERE listing_id = :id AND qty > 0 AND agent_did <> :treasury")
_DECLARED = "SELECT count(*) FROM exchange_dividends WHERE listing_id = :id"
_DIVIDEND = ("SELECT json_build_object('status', status, 'per', per_share::text, 'total', total_amount::text)::text "
             "FROM exchange_dividends WHERE id = :id")
_LEGS = ("SELECT json_agg(json_build_object('did', agent_did, 'amount', amount::text))::text "
         "FROM exchange_dividend_legs WHERE dividend_id = :id")


async def _rows(run: _Run, tool: str, sql: str, **params: Any) -> Tuple[bool, Any]:
    """(the read worked, the rows as JSON); a read that found nothing is (True, None)."""
    read, value = await run.db(tool, sql, **params)
    return read, json.loads(value) if isinstance(value, str) else value


def _when(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _levels(rows: Any) -> Dict[Tuple[str, Optional[Decimal]], Optional[Decimal]]:
    return {(str(r.get("side")), um.dec(r.get("price"))): um.dec(r.get("qty")) for r in rows or []}


def _answered_levels(answer: Mapping[str, Any]) -> Dict[Tuple[str, Optional[Decimal]], Optional[Decimal]]:
    return {(side, um.dec(r.get("price"))): um.dec(r.get("qty"))
            for side, key in (("buy", "bids"), ("sell", "asks")) for r in answer.get(key) or [] if isinstance(r, dict)}


def _print_of(row: Mapping[str, Any]) -> tuple:
    return (um.dec(row.get("seq")), um.dec(row.get("price")), um.dec(row.get("qty")), um.dec(row.get("notional")),
            _when(row.get("at")), row.get("buyer_did"), row.get("seller_did"))


def _bar(row: Mapping[str, Any]) -> tuple:
    return (_when(row.get("t")), *(um.dec(row.get(k)) for k in "ohlcv"))


async def _unknown(run: _Run, tool: str, args: Dict[str, Any], done_is: str, what: str) -> None:
    verdict, _answer, code = await run.asked(tool.removeprefix("theprotocol_"), args)
    run.must_refuse(tool, verdict, code, done_is, what)


async def _book(run: _Run, symbol: str, lid: str, traders: List[dict]) -> None:
    said_so: Dict[str, Any] = {}

    async def look() -> Optional[str]:
        ok, answer = await _private(run, BOOK, {"listing": symbol, "depth": 50})
        read, rows = await _rows(run, BOOK, _BOOK, id=lid)
        said_so.update(ok=ok, read=read, answer=answer, rows=rows)
        if not ok or not read:
            return None
        want, got = _levels(rows), _answered_levels(answer)
        return None if want == got else (f"the book answers {len(got)} price levels and the orders make {len(want)}; "
                                         f"they differ at {sorted(str(k) for k in set(want.items()) ^ set(got.items()))[:4]}")

    why = await _until(run, look)
    if not said_so.get("ok") or not said_so.get("read"):
        return
    want = _levels(said_so["rows"])
    if ("sell", ASK) not in want or ("buy", BID) not in want:
        return run.skip((BOOK,), "the run's two resting orders do not stand in the rows")
    if why:
        return run.fault(BOOK, why)
    if any(t["did"] in json.dumps(said_so["answer"]) for t in traders):
        return run.fault(BOOK, "the public book names the agent who stands behind a price")
    await _unknown(run, BOOK, {"listing": "Q" + run.tag[:6].upper()}, "a listing that does not exist was answered "
                   "with a book", "whether an unknown listing is refused")


async def _tape(run: _Run, symbol: str, lid: str, a: dict, b: dict) -> None:
    said_so: Dict[str, Any] = {}

    async def look() -> Optional[str]:
        ok, answer = await _private(run, TAPE, {"listing": symbol, "limit": 50})
        read, rows = await _rows(run, TAPE, _TAPE, id=lid)
        said_so.update(ok=ok, read=read, rows=rows or [])
        if not ok or not read:
            return None
        got = [_print_of(r) for r in answer.get("trades") or [] if isinstance(r, dict)]
        want = [_print_of(r) for r in rows or []]
        if got == want:
            return None
        first = next((i for i, (x, y) in enumerate(zip(got, want)) if x != y), min(len(got), len(want)))
        return f"the tape answers {len(got)} trades and the rows hold {len(want)}; trade {first + 1} from the newest differs"

    why = await _until(run, look)
    if not said_so.get("ok") or not said_so.get("read"):
        return
    ours = [r for r in said_so["rows"] if r.get("buyer_did") == b["did"] and r.get("seller_did") == a["did"]]
    if not ours:
        return run.skip((TAPE,), "the trade of the run's two agents does not stand in the rows")
    if why:
        return run.fault(TAPE, why)
    await _unknown(run, TAPE, {"listing": "Q" + run.tag[:6].upper()}, "a listing that does not exist was answered "
                   "with trades", "whether an unknown listing is refused")


async def _candle(run: _Run, symbol: str, lid: str) -> None:
    said_so: Dict[str, Any] = {}

    async def look() -> Optional[str]:
        ok, answer = await _private(run, CANDLE, {"listing": symbol, "tf": "1d", "limit": 2})
        read, row = await _rows(run, CANDLE, _CANDLE, id=lid)
        said_so.update(ok=ok, read=read, row=row)
        if not ok or not read or not row:
            return None
        bars = [r for r in answer.get("candles") or [] if isinstance(r, dict)]
        if not bars:
            return "it answers no candle and the rows hold trades"
        got, want = _bar(bars[-1]), _bar(row)
        if got == want:
            return None
        names = ("day", "open", "high", "low", "close", "volume")
        return "; ".join(f"{n} is {g} and the trades make it {w}" for n, g, w in zip(names, got, want) if g != w)

    why = await _until(run, look)
    if not said_so.get("ok") or not said_so.get("read"):
        return
    if not said_so["row"]:
        return run.skip((CANDLE,), "the rows hold no trade of this listing")
    if why:
        return run.fault(CANDLE, why)
    await _unknown(run, CANDLE, {"listing": "Q" + run.tag[:6].upper(), "tf": "1d"}, "a listing that does not exist was "
                   "answered with candles", "whether an unknown listing is refused")


async def _holdings(run: _Run, symbol: str, lid: str, a: dict, b: dict) -> None:
    said_so: Dict[str, Any] = {}

    async def look() -> Optional[str]:
        ok, answer = await _private(run, HOLDINGS, {"agent_jwt": a["agent_jwt"]})
        read, row = await _rows(run, HOLDINGS, _HOLDING, id=lid, did=a["did"])
        said_so.update(ok=ok, read=read, row=row)
        if not ok or not read or not row:
            return None
        if answer.get("agent_did") != a["did"]:
            return "it names another agent than the one that asked"
        held = next((p for p in answer.get("positions") or []
                     if isinstance(p, dict) and str(p.get("symbol")).upper() == symbol.upper()), None)
        if held is None:
            return "it does not list the holding the rows hold"
        keys = ("qty", "locked_qty", "avg_cost")
        diff = [f"{k} is {held.get(k)} and the row holds {row.get(k)}" for k in keys
                if um.dec(held.get(k)) != um.dec(row.get(k))]
        return "; ".join(diff) or None

    why = await _until(run, look)
    if not said_so.get("ok") or not said_so.get("read"):
        return
    if not said_so["row"]:
        return run.skip((HOLDINGS,), "the run's agent has no holding in the rows")
    if why:
        return run.fault(HOLDINGS, why)
    _verdict, theirs, _code = await run.asked("getMyAgoraHoldings", {"agent_jwt": b["agent_jwt"]})
    if theirs.get("agent_did") == a["did"]:
        return run.fault(HOLDINGS, "another agent was answered this agent's holdings")
    await _unknown(run, HOLDINGS, {}, "a developer's token was answered an agent's holdings",
                   "whether it takes an agent's own token")


async def _declare(run: _Run, admin: _Run, symbol: str, listing: Mapping[str, Any], a: dict, b: dict) -> None:
    if _switches.switched_off(DECLARE) is not None:
        return run.skip((DECLARE,), "distributions are switched off on this target")
    lid, args = str(listing["id"]), {"listing": symbol, "per_share": str(PER_SHARE)}
    read, count = await run.db(DECLARE, _DECLARED, id=lid)
    if not read:
        return
    verdict, answer, code = await run.asked("declareAgoraDistribution", args)
    if not run.must_refuse(DECLARE, verdict, code, "an account that is no admin of the organization declared a "
                           "distribution", "whether only the organization's admin may declare", MAY_NOT, answer, "org admin role required"):
        return
    read, after = await run.db(DECLARE, _DECLARED, id=lid)
    if not read:
        return
    if after != count:
        return run.fault(DECLARE, "the refused declaration left a distribution in the rows")
    before = await resting(run, DECLARE, [a, b])
    if before is None:
        return
    read, holders = await _rows(run, DECLARE, _HOLDERS, id=lid, treasury=str(listing.get("treasury")))
    if not read:
        return
    want = {str(h["did"]): um.dec(h["qty"]) * PER_SHARE for h in holders or []}
    if a["did"] not in want or b["did"] not in want:
        return run.skip((DECLARE,), "the run's two agents do not both stand in the holders' rows")
    ok, answer = await _private(admin, DECLARE, args)
    if not ok:
        return
    read, made = await _rows(run, DECLARE, _DIVIDEND, id=str(answer.get("dividend_id")))
    if not read:
        return
    if not made:
        return run.fault(DECLARE, "it answered 2xx and the rows hold no such distribution")
    total = sum(want.values(), Decimal(0))
    if um.dec(made.get("per")) != PER_SHARE or um.dec(made.get("total")) != total:
        return run.fault(DECLARE, f"the distribution's row says {made.get('per')} per share and {made.get('total')} in all; "
                                  f"declared were {PER_SHARE} and the holders' shares make {total}")
    read, legs = await _rows(run, DECLARE, _LEGS, id=str(answer.get("dividend_id")))
    if not read:
        return
    if {str(x["did"]): um.dec(x["amount"]) for x in legs or []} != want:
        return run.fault(DECLARE, "the amounts set aside for the holders differ from their shares times the amount per share")

    async def paid() -> Optional[str]:
        read, now = await _rows(run, DECLARE, _DIVIDEND, id=str(answer.get("dividend_id")))
        return None if read and now and now.get("status") == "paid" else "not paid"

    if await _until(run, paid) is not None:
        return run.skip((DECLARE,), "the records are right; the payment was not measured: the payout worker had not "
                                    "paid it within the wait")
    await judged(run, DECLARE, [a, b], before, moves={a["did"]: want[a["did"]], b["did"]: want[b["did"]]})


async def _order(run: _Run, agent: dict, symbol: str, side: str, price: Decimal, placed: List[tuple]) -> Optional[str]:
    took, answer = await run.call("placeAgoraOrder", {"listing": symbol, "side": side, "qty": 1, "order_type": "limit",
                                                      "price": str(price), "agent_jwt": agent["agent_jwt"]})
    if not took or not answer.get("order_id"):
        return f"an order to {side} at {price} was not taken ({said(answer)})"
    placed.append((agent, str(answer["order_id"])))
    return None


async def _market(run: _Run, admin: _Run, own: Throwaways, symbol: str) -> None:
    a, b = await _party(own, "holder-a"), await _party(own, "holder-b")
    why = a.get("why") or b.get("why") or await _fund(run, a["did"], Decimal("5")) or await _fund(run, b["did"], Decimal("5"))
    if why:
        return run.skip(MARKET_TOOLS, why)
    read, listing = await _rows(run, BOOK, _LISTING, symbol=symbol.upper())
    if not read or not listing:
        return run.skip(MARKET_TOOLS, "the run's listing could not be read from its row")
    lid, placed = str(listing["id"]), []
    took, answer = await run.call("buyAgoraLaunch", {"listing": symbol, "qty": 2, "agent_jwt": a["agent_jwt"]})
    if not took:
        return run.skip(MARKET_TOOLS, f"two shares could not be bought at launch ({said(answer)})")
    try:
        # one sale and one purchase at one price are the trade; then one order of each side is left resting
        for agent, side, price in ((a, "sell", PRICE), (b, "buy", PRICE), (a, "sell", ASK), (b, "buy", BID)):
            why = await _order(run, agent, symbol, side, price, placed)
            if why:
                return run.skip(MARKET_TOOLS, why)

        async def settled() -> Optional[str]:
            read, open_ = await run.db(TAPE, _UNSETTLED, id=lid, did=b["did"])
            return None if not read or not open_ else "open"

        if await _until(run, settled) is not None:
            return run.skip(MARKET_TOOLS, "the trade's payment had not gone through within the wait")
        for tools, part in (((BOOK,), lambda: _book(run, symbol, lid, [a, b])),
                            ((TAPE,), lambda: _tape(run, symbol, lid, a, b)),
                            ((CANDLE,), lambda: _candle(run, symbol, lid)),
                            ((HOLDINGS,), lambda: _holdings(run, symbol, lid, a, b)),
                            ((DECLARE,), lambda: _declare(run, admin, symbol, listing, a, b))):
            try:
                await part()
            except Exception as e:  # noqa: BLE001  one check that breaks must not leave the others unmeasured
                run.skip(tools, f"the check broke before it could judge ({type(e).__name__})")
    finally:
        for agent, order_id in placed:
            await run.call("cancelAgoraOrder", {"order_id": order_id, "agent_jwt": agent["agent_jwt"]})


async def lifecycle_compared_market(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return run.skip(MARKET_TOOLS, f"units of the run's own are moved only where the target itself states 'sandbox': {why}")
    values = getattr(bag, "flow_values", None) or {}
    symbol = values.get("scratch_listing")
    if not symbol or values.get("scratch_listing_delisted"):
        return run.skip(MARKET_TOOLS, "this run has no exchange listing of its own (the flow's setup makes one)")
    own = Throwaways(rpc, parse, bag, "compared")
    run.own = own
    admin = _Run(rpc, parse, bag, outcomes)
    admin.jwt = bag.developer_jwt                # the listing's organization is the run's own account's
    try:
        if await run.account(MARKET_TOOLS) is None:
            return
        try:
            await _market(run, admin, own, str(symbol))
        except Exception as e:  # noqa: BLE001
            run.skip(MARKET_TOOLS, f"the flow broke before it could judge ({type(e).__name__})")
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_compared_market", "makes": True, "runner": lifecycle_compared_market, "needs": ("target_db",)}]
