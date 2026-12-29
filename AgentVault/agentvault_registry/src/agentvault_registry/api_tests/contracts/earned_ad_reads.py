"""Admin reads, each held to the fields it must answer and to a second source (order 89-MT2, the first 50).

These tools passed on any answer. The 50 here were chosen by what somebody acts on: money first, then enforcement and
accounts, federation, the workers, then events and support; health probes, canary streams and diagnostics come later.

Each Read says which fields the answer must have, what it is compared with and what an empty answer means. One
`admin_effect: <tool>` row per tool carries the comparison:
  passed        the answer agrees with the second source;
  failed        a field is missing or the two disagree (the sentence names both values);
  not measured  there was nothing to compare, or the second source could not be asked, and the row says which.

A second source is another route, the ledger, the event store or the target's own database (read only). A figure that
moves while the run reads it is taken before and after the call and must lie between the two. Nothing moves value. The
two subjects the run makes itself (an agent flag, a collusion ring entry) are rows in the target's database, so they
are made only where the target states "sandbox", and removed again.

This module holds the frame and the money and account reads; earned_ad_reads_net.py holds the rest.
"""
from __future__ import annotations

import json
import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from agentvault_registry.api_tests.contracts.earned_agent_public import _d, _db_write, _rest, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, effect, effect_name, effect_unmeasured, lc,
)

NUM = (int, float, str)          # money may be written as a decimal string
TOL = 1e-6
REMOVE_MARK = "mcp-tester:"      # on every row the run writes, so a later run removes what an interrupted one left


class Idle(str):
    """A comparison's word for "there was nothing here to compare": the row is not measured, with this reason."""


class NoSource(Exception):
    """The second source could not be asked: the row is not measured, with these words."""


# ── small pure helpers ──────────────────────────────────────────────────────────────────────────────────────────────


def num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def at(answer: Any, path: str) -> Tuple[bool, Any]:
    v = answer
    for key in path.split("."):
        if not isinstance(v, dict) or key not in v:
            return False, None
        v = v[key]
    return True, v


def fields_problem(answer: Any, fields: Mapping[str, Any]) -> Optional[str]:
    """Every named field is there, with its type (NUM: a number, or a string that reads as one)."""
    for path, kind in fields.items():
        there, v = at(answer, path)
        if not there:
            return f"the answer has no field {path!r}"
        if kind is NUM:
            if num(v) is None:
                return f"field {path!r} is not a number: {type(v).__name__}"
        elif kind is int and isinstance(v, bool):
            return f"field {path!r} is a bool, not a count"
        elif not isinstance(v, kind):
            return f"field {path!r} is a {type(v).__name__}"
    return None


def within(got: Any, before: Any, after: Any) -> bool:
    g, b, a = num(got), num(before), num(after)
    if g is None or b is None or a is None:
        return False
    return min(b, a) - TOL <= g <= max(b, a) + TOL


def count_problem(what: str, got: Any, before: Any, after: Any, cap: Optional[int] = None) -> Optional[str]:
    """A count against the second source's reading before and after the call (both cut at `cap` for a capped list)."""
    if cap is not None:
        before, after = min(int(before), cap), min(int(after), cap)
    if within(got, before, after):
        return None
    return f"{what} reads {got!r}; the second source reads {before} before the call and {after} after it"


# ── one read and its runner ─────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Read:
    tool: str                                   # without "theprotocol_"
    fields: Mapping[str, Any]
    against: str                                # the second source, in words
    compare: Callable[[dict, Any, Any], Optional[str]]          # (answer, before, after): None, a fault or Idle
    second: Optional[Callable[["Ctx"], Awaitable[Any]]] = None
    lookup: Optional[Callable[["Ctx", dict], Awaitable[Any]]] = None    # reads `after` for what the answer named
    args: Callable[[Any], Dict[str, Any]] = lambda before: {}      # the lifecycle's call, from what `second` read
    sweep_args: Mapping[str, Any] = field(default_factory=dict)        # the sweep's own call
    subject: Optional[Callable[["Ctx"], Awaitable[None]]] = None        # makes the row's subject; records its undo
    personal: bool = False                      # the run record keeps the answer's shape only
    contract: bool = True                       # False: the sweep's contract is written by hand (a required argument)
    own_filter: bool = False                    # its subject is in the list right now: the list's filter row too (89-MT5)
    # (answer, before, after) -> the figures moved under this read. Given, a disagreement is read again up to `settle`
    # times, SETTLE_PAUSE_S apart, and is red only if it was seen while they stood still: one source follows the other
    # a few seconds late, and other flows move them at the same moment (V0689's pair proof)
    moved: Optional[Callable[[dict, Any, Any], bool]] = None
    settle: int = 0


class Ctx:
    """What a Read's second source and subject work with."""

    def __init__(self, rpc: Any, parse: Any, bag: Any):
        self.rpc, self.parse, self.bag = rpc, parse, bag
        self.made: Dict[str, Any] = {}
        self.undo: List[Callable[[], Awaitable[None]]] = []
        self._throwaways: Optional[Throwaways] = None

    async def route(self, endpoint: str, params: Optional[Dict[str, Any]] = None) -> Any:
        st, body = await _rest(self.bag, self.parse, "GET", endpoint, params=params)
        if st != 200:
            raise NoSource(f"GET {endpoint} answered HTTP {st}")
        return body

    async def db(self, sql: str, **params: Any) -> Any:
        value, why = await lc()._target_db(self.bag, sql, params)
        if why:
            raise NoSource(f"the target's database could not be read ({why})")
        return value

    async def count(self, sql: str, **params: Any) -> int:
        return int(await self.db(sql, **params) or 0)

    async def db_json(self, sql: str, **params: Any) -> Any:
        value = await self.db(sql, **params)
        return json.loads(value) if isinstance(value, str) else value

    async def tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        ok, body, code = await self.bag.rpc_admin("theprotocol_" + name, args, jwt=self.bag.developer_jwt, timeout=30)
        got = _d(self.parse(body) if isinstance(body, dict) else {})
        if not ok or got.get("upstream_error") or got.get("error"):
            raise NoSource(f"{name} could not be asked (HTTP {code})")
        return got

    async def event_store(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """The event store's own answer, by the admin bridge's query tool."""
        args: Dict[str, Any] = {"path": path}
        if params:
            args["params"] = params
        got = await self.tool("adminQueryEventStore", args)
        if got.get("ok") is not True:
            raise NoSource(f"the event store answered HTTP {got.get('status_code')} for {path}")
        return got.get("response")

    async def sandbox(self) -> None:
        """Raise unless the target itself states "sandbox": only there may the run write a row into its database."""
        ok, body, code = await self.rpc("theprotocol_getPublicRegistryConfig", {}, jwt=self.bag.developer_jwt,
                                        timeout=30)
        staged, why = sandbox_stated(bool(ok), code, _d(self.parse(body)) if ok else None)
        if not staged:
            raise NoSource(f"the list is empty and the run writes a subject only where the target states 'sandbox': {why}")

    def throwaways(self) -> Throwaways:
        """This lifecycle's own accounts and agents, closed after its undos."""
        if self._throwaways is None:
            self._throwaways = Throwaways(self.rpc, self.parse, self.bag, "reads")
        return self._throwaways

    async def agent_of_our_own(self) -> str:
        """The DID of one agent of a throwaway developer, made once per lifecycle."""
        if "did" not in self.made:
            dev = await self.throwaways().developer("reads")
            agent = await self.throwaways().agent(dev, "a")
            if agent.get("why"):
                raise NoSource(f"no agent of the run's own could be made: {agent['why']}")
            self.made["did"] = agent["did"]
        return self.made["did"]

    async def write(self, sql: str, **params: Any) -> None:
        _n, why = await _db_write(self.bag, sql, params)
        if why:
            raise NoSource(f"the target's database could not be written ({why})")

    async def close(self) -> None:
        for undo in reversed(self.undo):
            try:
                await undo()
            except Exception:  # noqa: BLE001 — one row left behind must not keep the next one
                pass
        self.undo = []
        if self._throwaways is not None:
            await self._throwaways.close()


def _full(tool: str) -> str:
    return "theprotocol_" + tool


async def run_read(read: Read, ctx: Ctx, outcomes: Dict[str, dict]) -> None:
    tool = _full(read.tool)
    name = effect_name(tool)
    try:
        if read.subject is not None:
            await read.subject(ctx)
        before = await read.second(ctx) if read.second else None
        ok, answer = await effect(ctx.bag, ctx.parse, tool, read.args(before), outcomes)
        row = outcomes.get(name)
        if row is not None and read.personal:
            row["result_excerpt"] = lc().result_excerpt(answer, shape_only=True)
        if not ok:
            return
        # a route that cannot read one of its sources names it under "unread" and leaves those figures empty (89-AM)
        unread = answer.get("unread") if isinstance(answer, dict) else None
        if unread:
            effect_unmeasured(outcomes, tool, f"the registry says it could not read: {str(unread)[:160]}")
            return
        if read.own_filter:
            from agentvault_registry.api_tests.contracts import probe_seeds
            await probe_seeds.measure_own_filter(tool, ctx.bag, outcomes, f"the read row of {read.tool}")
        found = fields_problem(answer, read.fields)
        if found is None:
            if read.lookup is not None:
                after = await read.lookup(ctx, answer)
            else:
                after = await read.second(ctx) if read.second else None
            found = read.compare(answer, before, after)
            if found and not isinstance(found, Idle) and read.moved is not None:
                found = await _settled(read, ctx, outcomes, tool, found, read.moved(answer, before, after))
        if isinstance(found, Idle):
            effect_unmeasured(outcomes, tool, str(found))
        elif found:
            lc()._bugfind(outcomes, name, "admin", f"{read.tool}: {found} (compared with {read.against})")
    except NoSource as e:
        effect_unmeasured(outcomes, tool, str(e))
    except Exception as e:  # noqa: BLE001 — one read that cannot be judged must not lose the others
        lc()._bugfind(outcomes, name, "admin", f"{read.tool}: the answer could not be judged ({type(e).__name__})")


SETTLE_PAUSE_S = 3.0
MOVING = ("the figures moved during every read (other flows paid or funded at the same moment), and the event store "
          "follows the ledger a few seconds late: no still moment to compare them in")


async def _settled(read: Read, ctx: Ctx, outcomes: Dict[str, dict], tool: str, found: str, moving: bool) -> Optional[str]:
    """Reads a disagreement again while the figures may still be on their way: None as soon as they agree, else the
    last disagreement seen while they stood still, else Idle(MOVING)."""
    still = None if moving else found
    for _ in range(read.settle):
        await asyncio.sleep(SETTLE_PAUSE_S)
        before = await read.second(ctx)
        ok, answer = await effect(ctx.bag, ctx.parse, tool, read.args(before), outcomes)
        if not ok:
            return still or Idle(MOVING)
        again = fields_problem(answer, read.fields)
        if again:
            return again
        after = await read.second(ctx)
        found = read.compare(answer, before, after)
        if not found or isinstance(found, Idle):
            return found
        if not read.moved(answer, before, after):
            still = found
    return still or Idle(MOVING)


async def run_reads(reads: Sequence[Read], rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    if getattr(bag, "rpc_admin", None) is None:
        for read in reads:
            effect_unmeasured(outcomes, _full(read.tool), "this flow carries no admin bridge (bag.rpc_admin)")
        return
    ctx = Ctx(rpc, parse, bag)
    try:
        for read in reads:
            await run_read(read, ctx, outcomes)
    finally:
        await ctx.close()


def lifecycle(reads: Sequence[Read]) -> Callable[..., Awaitable[None]]:
    async def runner(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
        await run_reads(reads, rpc, parse, bag, outcomes)
    return runner


# ── money ───────────────────────────────────────────────────────────────────────────────────────────────────────────

TREASURY_ROUTE = "/api/v1/admin/treasury/aggregate"
BALANCES_ROUTE = "/api/v1/admin/eventstore-balances"


async def _supply_audit(ctx: Ctx) -> dict:
    got = _d(_d(await ctx.route(TREASURY_ROUTE, {"period": "24h"})).get("supply_audit"))
    if "tokens_issued" not in got:
        raise NoSource("the treasury view carries no supply audit (the event store was not read)")
    return got


def c_supply(a: dict, before: dict, after: dict) -> Optional[str]:
    got = a["A"]
    delta = num(got["delta"])
    if abs(delta - (num(after.get("delta")) or 0.0)) > TOL:
        return f"the supply delta reads {delta}, the treasury view {after.get('delta')}"
    if not within(got["total_issued"], before.get("tokens_issued"), after.get("tokens_issued")):
        return (f"total_issued reads {got['total_issued']}, the treasury view {before.get('tokens_issued')} before and "
                f"{after.get('tokens_issued')} after")
    if abs(delta) <= TOL and got["status"] != "OK":
        return f"the delta is 0 and the status reads {got['status']!r}"
    return None


async def _treasury(ctx: Ctx) -> dict:
    got = _d(_d(await ctx.route(TREASURY_ROUTE, {"period": "24h"})).get("treasury"))
    if got.get("error") or not got.get("treasury_did") or num(got.get("balance")) is None:
        raise NoSource("the ledger's treasury balance could not be read")
    return got


def _liquid_by_did(listing: Any) -> Dict[str, Any]:
    return {r.get("agent_did"): r.get("liquid_balance") for r in _d(listing).get("agents") or [] if isinstance(r, dict)}


def _of_account(listing: Dict[str, Any], did: str) -> List[Any]:
    """The balances a listing holds for one account. The event store keys a system account once per ledger that feeds it,
    as <did>@<frame>, so the rows of an account are the exact DID and its rows under such a suffix."""
    return [value for key, value in listing.items() if key == did or str(key).rpartition("@")[0] == did]


def c_balances(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["total_agents"] != len(a["agents"]):
        return f"total_agents reads {a['total_agents']} and {len(a['agents'])} accounts are listed"
    listed = _of_account(_liquid_by_did(a), after["treasury_did"])
    if not listed:
        return f"the ledger holds {after['balance']} for the treasury and the event store lists no balance for it"
    if not any(within(value, before["balance"], after["balance"]) for value in listed):
        return (f"the event store reads {listed} for the treasury, the ledger {before['balance']} before and "
                f"{after['balance']} after")
    return None


SETTLE = 4     # the treasury rows read again up to four times while the treasury moves (run_read's settle)


def _treasury_rows_moved(did: str, before: Dict[str, Any], after: Dict[str, Any]) -> bool:
    keys = {k for k in set(before) | set(after) if k == did or str(k).rpartition("@")[0] == did}
    return any(num(before.get(k)) != num(after.get(k)) for k in keys)


async def _event_balances(ctx: Ctx) -> Dict[str, Any]:
    return _liquid_by_did(await ctx.route(BALANCES_ROUTE))


def c_treasury(a: dict, before: Dict[str, Any], after: Dict[str, Any]) -> Optional[str]:
    t = a["treasury"]
    if t.get("error"):
        return f"the answer says the treasury could not be read: {str(t['error'])[:120]}"
    did = t["treasury_did"]
    rows = [key for key in after if key in before and (key == did or str(key).rpartition("@")[0] == did)]
    if not rows:
        return "the event store lists no balance for the treasury this answer names"
    if not any(within(t["balance"], before[key], after[key]) for key in rows):
        return (f"the treasury reads {t['balance']}, the event store {[before[k] for k in rows]} before and "
                f"{[after[k] for k in rows]} after")
    return None


async def _bridge_rows(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM cross_frame_transfers WHERE created_at >= now() - interval '7 days'")


def c_bridge(a: dict, before: int, after: int) -> Optional[str]:
    got = a["async"]
    if sum(got["status_counts"].values()) != got["total"]:
        return f"the states add up to {sum(got['status_counts'].values())}, total reads {got['total']}"
    fault = count_problem("async.total", got["total"], before, after)
    if fault is None and got["total"] == 0 and after == 0:
        return Idle("no transfer between networks in the last 7 days, and one needs a second network")
    return fault


def c_funding(a: dict, before: Any, after: Any) -> Optional[str]:
    valid = a["valid_sources"]
    strangers = [s for s in a["default_waterfall"] if s not in valid]
    if not a["default_waterfall"] or strangers:
        return f"the default waterfall {a['default_waterfall']} is not made of the valid sources {valid}"
    return Idle("only the ledger service holds this policy, so there is no second source to compare it with")


async def _pricing_version(ctx: Ctx) -> Any:
    return await ctx.db("SELECT version FROM fiat_pricing_config WHERE is_active ORDER BY version DESC LIMIT 1")


def c_pricing(a: dict, before: Any, after: Any) -> Optional[str]:
    active = a.get("active")
    if after is None:
        return None if a["fallback_in_use"] and active is None else \
            f"no pricing is active in the database and the answer reads fallback_in_use={a['fallback_in_use']}"
    if a["fallback_in_use"] or not isinstance(active, dict):
        return f"pricing version {after} is active in the database and the answer says the built-in one applies"
    if str(active.get("version")) != str(after):
        return f"the active version reads {active.get('version')}, the database {after}"
    return None


NO_PURCHASE = "no fiat purchase in 30 days, and the run cannot make one (a purchase needs a Stripe checkout)"


async def _purchases(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM fiat_purchases WHERE created_at >= now() - interval '30 days'")


def c_purchases(a: dict, before: int, after: int) -> Optional[str]:
    fault = count_problem("total", a["total"], before, after)
    if fault is None and len(a["rows"]) != min(a["total"], a["limit"]):
        fault = f"total reads {a['total']} and {len(a['rows'])} rows are listed (limit {a['limit']})"
    if fault is None and a["total"] == 0:
        return Idle(NO_PURCHASE)
    return fault


async def _completed_purchases(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM fiat_purchases WHERE status = 'completed' "
                           "AND created_at >= now() - interval '30 days'")


def c_fiat_stats(a: dict, before: int, after: int) -> Optional[str]:
    if a["window_days"] != 30:
        return f"window_days reads {a['window_days']} for a call that names none"
    fault = count_problem("completed_count", a["completed_count"], before, after)
    if fault is None and a["completed_count"] == 0 and a["pending_count"] == 0:
        return Idle(NO_PURCHASE)
    return fault


async def _audit_delta(ctx: Ctx) -> float:
    got = num(_d(_d(await ctx.route("/api/v1/admin/simulation/supply-audit")).get("A")).get("delta"))
    if got is None:
        raise NoSource("the event store's supply audit could not be read")
    return got


def c_auditor_status(a: dict, before: float, after: float) -> Optional[str]:
    reporting = a["summary"]["registries_reporting"]
    if reporting != len(a["per_registry"]):
        return f"registries_reporting reads {reporting} and {len(a['per_registry'])} are listed"
    live = num(a["summary"].get("live_delta"))
    if live is None:
        return Idle("the supply auditor has reported no cycle here yet")
    if abs(live - after) > TOL:
        return f"live_delta reads {live}, the event store's own audit {after}"
    return None


async def _breaches_24h(ctx: Ctx) -> int:
    got = _d(_d(await ctx.route("/api/v1/admin/supply-auditor/status")).get("summary")).get("breaches_24h")
    if not isinstance(got, int):
        raise NoSource("the auditor's status names no count of breaches")
    return got


def c_auditor_events(a: dict, before: int, after: int) -> Optional[str]:
    if a["total_returned"] != len(a["events"]):
        return f"total_returned reads {a['total_returned']} and {len(a['events'])} events are listed"
    if not a["events"]:
        if after:
            return f"the status counts {after} breach(es) in 24 h and no event is listed"
        return Idle("no breach on record; one cannot be made on purpose, it would mean breaking the supply")
    return None


MONEY: Tuple[Read, ...] = (
    Read("getAdminSimulationSupplyAudit",
         {"A.delta": NUM, "A.status": str, "A.total_issued": NUM, "A.total_circulating": NUM},
         "the supply audit inside the treasury view", c_supply, second=_supply_audit),
    Read("getEventStoreBalances", {"agents": list, "total_agents": int, "total_liquid": NUM},
         "the ledger's treasury balance", c_balances, second=_treasury, personal=True,
         moved=lambda a, before, after: num(before["balance"]) != num(after["balance"]), settle=SETTLE),
    Read("getTreasuryAggregate",
         {"supply_audit.delta": NUM, "treasury.balance": NUM, "treasury.treasury_did": str},
         "the event store's balance of the treasury", c_treasury, second=_event_balances,
         moved=lambda a, before, after: _treasury_rows_moved(a["treasury"]["treasury_did"], before, after), settle=SETTLE),
    Read("getBridgeAggregate", {"async.total": int, "async.status_counts": dict, "period": str},
         "the transfer rows in the database", c_bridge, second=_bridge_rows),
    Read("getPayoutFundingPolicy", {"policy": dict, "default_waterfall": list, "valid_sources": list},
         "nothing: one holder", c_funding),
    Read("getAdminFiatPricing", {"history": list, "fallback_in_use": bool},
         "the active pricing row in the database", c_pricing, second=_pricing_version),
    Read("getAdminFiatPurchases", {"total": int, "rows": list, "limit": int},
         "the purchase rows in the database", c_purchases, second=_purchases, personal=True),
    Read("getAdminFiatStats", {"window_days": int, "completed_count": int, "pending_count": int, "total_eur": NUM},
         "the purchase rows in the database", c_fiat_stats, second=_completed_purchases),
    Read("getSupplyAuditorStatus", {"summary.registries_reporting": int, "per_registry": list},
         "the event store's supply audit", c_auditor_status, second=_audit_delta),
    Read("getSupplyAuditorEvents", {"events": list, "total_returned": int},
         "the auditor status' breach count", c_auditor_events, second=_breaches_24h),
)


# ── enforcement and accounts ────────────────────────────────────────────────────────────────────────────────────────


async def _pending_actions(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM enforcement_actions WHERE status = 'pending_approval'")


def c_pending(a: dict, before: int, after: int) -> Optional[str]:
    fault = count_problem("total", a["total"], before, after)
    if fault is None and len(a["items"]) != min(a["total"], a["per_page"]):
        fault = f"total reads {a['total']} and {len(a['items'])} actions are listed (page of {a['per_page']})"
    if fault is None and a["total"] == 0:
        return Idle("no enforcement action waits for approval here")
    return fault


async def _policy_version(ctx: Ctx) -> int:
    return int(await ctx.db("SELECT version FROM registry_enforcement_policies WHERE is_active "
                            "ORDER BY version DESC LIMIT 1") or 0)


def c_policy(a: dict, before: int, after: int) -> Optional[str]:
    if a["version"] not in (before, after):
        return f"version reads {a['version']}, the active row in the database {after}"
    return None


async def _active_policy_sections(ctx: Ctx) -> List[str]:
    got = _d(_d(await ctx.route("/api/v1/admin/enforcement/policy")).get("policy_json"))
    if not got:
        raise NoSource("the active policy carries no sections")
    return sorted(got)


def c_defaults(a: dict, before: List[str], after: List[str]) -> Optional[str]:
    strangers = [s for s in after if s not in a]
    if strangers:
        return f"the active policy holds sections the defaults do not know: {strangers}"
    if not a["dispute_escalation"].get("levels"):
        return "the default offense ladder has no level"
    return None


async def _agents_count(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM agents")


def _listing(a: dict, key: str, before: int, after: int, empty: str) -> Optional[str]:
    fault = count_problem("total", a["total"], before, after)
    if fault is None and len(a[key]) != min(a["total"] - a.get("offset", 0), a["limit"]):
        fault = f"total reads {a['total']} and {len(a[key])} {key} are listed (limit {a['limit']})"
    if fault is None and a["total"] == 0:
        return Idle(empty)
    return fault


def c_agents(a: dict, before: int, after: int) -> Optional[str]:
    return _listing(a, "agents", before, after, "this registry holds no agent")


async def _developers_count(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM developers WHERE deleted_at IS NULL "
                           "AND is_federation_shadow IS NOT TRUE")


def c_developers(a: dict, before: int, after: int) -> Optional[str]:
    return _listing(a, "developers", before, after, "this registry holds no account")


async def _orphans_count(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM agents a JOIN developers d ON a.creator_developer_id = d.id "
                           "WHERE d.deleted_at IS NOT NULL")


def c_orphans(a: dict, before: int, after: int) -> Optional[str]:
    fault = _listing(a, "agents", before, after, "no agent's owner account is deleted here")
    if fault is None and any(x.get("creator_developer_deleted") is not True for x in a["agents"]):
        return "an agent is listed whose owner the answer does not call deleted"
    return fault


FLAG_COUNT = ("SELECT count(*) FROM agent_flags WHERE acknowledged_at IS NULL "
              "AND raised_at > now() - interval '24 hours'")
FLAG_REASON = REMOVE_MARK + " a flag the run raises to read it back"


async def _a_flag(ctx: Ctx) -> None:
    await _drop_flags(ctx, quietly=True)          # what an interrupted run left
    if await ctx.count(FLAG_COUNT):
        return
    await ctx.sandbox()
    did = await ctx.agent_of_our_own()
    await ctx.write("INSERT INTO agent_flags (agent_did, flag_type, reason, raised_at) "
                    "VALUES (:d, 'mcp_tester', :r, now())", d=did, r=FLAG_REASON)
    ctx.made["flag"] = did
    ctx.undo.append(lambda: _drop_flags(ctx))


async def _drop_flags(ctx: Ctx, quietly: bool = False) -> None:
    try:
        ok, body, code = await ctx.rpc("theprotocol_getPublicRegistryConfig", {}, jwt=ctx.bag.developer_jwt,
                                       timeout=30)
        if not sandbox_stated(bool(ok), code, _d(ctx.parse(body)) if ok else None)[0]:
            return
        await ctx.write("DELETE FROM agent_flags WHERE flag_type = 'mcp_tester' AND reason = :r", r=FLAG_REASON)
    except NoSource:
        if not quietly:
            raise


async def _flags(ctx: Ctx) -> Dict[str, Any]:
    return {"n": await ctx.count(FLAG_COUNT), "mine": ctx.made.get("flag")}


def c_flags(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["count"] != len(a["flags"]):
        return f"count reads {a['count']} and {len(a['flags'])} flags are listed"
    fault = count_problem("count", a["count"], before["n"], after["n"], cap=100)
    if fault is None and after["mine"] and after["mine"] not in [f.get("agent_did") for f in a["flags"]]:
        return "the flag the run raised on its own agent is not listed"
    if fault is None and a["count"] == 0:
        return Idle("no unacknowledged flag in the last 24 hours here")
    return fault


async def _mtls_rows(ctx: Ctx) -> Dict[str, int]:
    return await ctx.db_json(
        "SELECT json_build_object("
        "'enrolled', (SELECT count(*) FROM agents WHERE mtls_enabled AND spiffe_id IS NOT NULL), "
        "'revoked', (SELECT count(*) FROM agents WHERE mtls_enrolled_at IS NOT NULL AND NOT mtls_enabled))::text")


def c_ironhand(a: dict, before: dict, after: dict) -> Optional[str]:
    s = a["summary"]
    fault = count_problem("summary.db_enrolled", s["db_enrolled"], before["enrolled"], after["enrolled"]) \
        or count_problem("summary.db_revoked", s["db_revoked"], before["revoked"], after["revoked"])
    if fault is None and s["db_enrolled"] == 0 and s["db_revoked"] == 0:
        return Idle("no agent has a client certificate here")
    return fault


async def _an_audit_row(ctx: Ctx) -> Dict[str, str]:
    got = await ctx.db_json("SELECT json_build_object('id', id::text, 'action', action)::text "
                            "FROM security_audit_logs ORDER BY timestamp DESC LIMIT 1")
    if not got:
        raise NoSource("the audit log holds no row")
    return got


def c_audit(a: dict, before: dict, after: dict) -> Optional[str]:
    rows = [r for r in a["items"] if isinstance(r, dict)]
    if a["count"] != len(a["items"]):
        return f"count reads {a['count']} and {len(a['items'])} rows are listed"
    if [str(r.get("id")) for r in rows] != [str(before["id"])]:
        return f"asked for one row by its id, the answer lists {len(rows)} row(s) that are not it"
    if rows[0].get("action") != before["action"]:
        return "the row's action is not the one in the database"
    return None


async def _an_admission(ctx: Ctx) -> Dict[str, Any]:
    got = await ctx.db_json("SELECT json_build_object('id', id::text, 'state', federation_status, "
                            "'hash', policy_hash)::text FROM federated_registry_compliance ORDER BY id DESC LIMIT 1")
    if not got:
        raise NoSource("no registry was ever admitted here, so there is no admission to read")
    return got


def c_admission(a: dict, before: dict, after: dict) -> Optional[str]:
    for key, want in (("admission_id", "id"), ("federation_status", "state"), ("policy_hash", "hash")):
        if str(a[key]) not in (str(before[want]), str(after[want])):
            return f"{key} reads {a[key]!r}, the database {after[want]!r}"
    return None


ACCOUNTS: Tuple[Read, ...] = (
    Read("getEnforcementPending", {"items": list, "total": int, "per_page": int},
         "the waiting actions in the database", c_pending, second=_pending_actions),
    Read("getEnforcementPolicy", {"version": int, "is_active": bool},
         "the active policy row in the database", c_policy, second=_policy_version),
    Read("getEnforcementPolicyDefaults", {"dispute_escalation": dict, "staking_rewards": dict},
         "the sections of the active policy", c_defaults, second=_active_policy_sections),
    Read("getAdminAgents", {"agents": list, "total": int, "limit": int},
         "the agent rows in the database", c_agents, second=_agents_count, personal=True),
    Read("getAdminDevelopers", {"developers": list, "total": int, "limit": int},
         "the account rows in the database", c_developers, second=_developers_count, personal=True),
    Read("getAdminAgentOrphans", {"agents": list, "total": int, "limit": int},
         "the agents of deleted accounts in the database", c_orphans, second=_orphans_count, personal=True),
    Read("getAdminFlags", {"count": int, "by_type": dict, "flags": list},
         "the flag rows in the database", c_flags, second=_flags, subject=_a_flag),
    Read("listIronhandIdentities", {"summary.db_enrolled": int, "summary.db_revoked": int},
         "the enrolled agents in the database", c_ironhand, second=_mtls_rows, personal=True),
    Read("getAdminAuditLogs", {"count": int, "items": list},
         "the same row in the database", c_audit, second=_an_audit_row,
         args=lambda before: {"audit_id": before["id"]}, personal=True),
    Read("getAdmissionStatus", {"admission_id": str, "peer_registry_id": int, "federation_status": str},
         "the admission row in the database", c_admission, second=_an_admission,
         args=lambda before: {"admission_id": before["id"]}, contract=False),
)

def contracts(reads: Sequence[Read]) -> Dict[str, Dict[str, Any]]:
    """The sweep's contract of each read (mcp_contracts builds them): the call itself is held to the same fields, in
    place of the any-status probe."""
    out: Dict[str, Dict[str, Any]] = {}
    for read in reads:
        if not read.contract:
            continue
        types: Dict[str, Any] = {}
        for path, kind in read.fields.items():
            top, _, rest = path.partition(".")
            types[top] = dict if rest else ((int, float, str) if kind is NUM else kind)
        out[_full(read.tool)] = {
            "tier": "admin", "arguments": dict(read.sweep_args),
            "expect_keys": sorted(types), "expect_types": types, "override_coverage_fan": True,
            "excerpt_shape_only": read.personal}
    return out


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_reads_money", "runner": lifecycle(MONEY)},
    {"name": "earn_reads_accounts", "makes": True, "runner": lifecycle(ACCOUNTS)},
]
