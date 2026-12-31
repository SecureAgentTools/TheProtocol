"""V0683 83-GR: an audit grant's ledger reads (the developer and organization scopes): a question checked before it is asked, the grant's own
accounts as the only parties, and every other party named "outside party N" within one answer.

  - The question: a closed list of keys per read (QUESTIONS); a window of at most 31 days (findings: 7 days), a page of at most 200 events,
    this registry's own ledger only, never a prefix. Anything else is refused (422) before anything is read. The checked question is what the
    read log keeps beside its fingerprint (services/audit_grants._log_read), so the audited party sees what was asked.
  - The parties: the scope's accounts, derived here (a developer's agents; an organization's agents and its treasury account) and sent to the
    ledger's search as its parties filter, whose echo is checked; an account the grantee names must be one of them; a transaction is traced
    only when one of its legs is the scope's (otherwise: not found, the same answer as an id that does not exist).
  - The answer: each event projected onto a closed list of fields (no memo, no free text, no route notes, no idempotency key), and every party
    outside the scope named "outside party 1", "outside party 2", ... in the order it first appears in that answer (`Names`). The developer
    scope's transactions read takes the same step.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.parse
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

# ---- the question --------------------------------------------------------------------------------------------------------------------------

QUESTIONS: Dict[str, Tuple[str, ...]] = {
    "ledger_search": ("start", "end", "event_type", "transaction_id", "party", "limit", "offset", "order"),
    "ledger_trace": ("transaction_id",),
    "ledger_findings": ("start", "end"),
}
WINDOW_MAX = {"ledger_search": dt.timedelta(days=31), "ledger_findings": dt.timedelta(days=7)}
WINDOW_DEFAULT = dt.timedelta(days=1)
LIMIT_MAX = 200
LIMIT_DEFAULT = 50
OFFSET_MAX = 10_000
EVENT_TYPES_MAX = 10
VALUE_MAX = 200

_ID = re.compile(r"^(?!\.+$)[A-Za-z0-9:._@-]{1,160}$")     # a transaction id: no wildcard, no path, not dots alone
_DID = re.compile(r"^did:[a-z0-9]+:[A-Za-z0-9:._%-]{1,200}$")
_EVENT_TYPE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

# ---- how the ledger is asked ---------------------------------------------------------------------------------------------------------------

PAGE = 1000                  # the store's largest search page
PARTIES_PER_READ = 40        # accounts per store search (as the transactions read: the request line stays well under 8 KB)
TRACE_LIMIT = 500            # the legs one trace reads
FINDINGS_CAP = 10_000        # the events one findings read reads

# ---- what an answer carries ----------------------------------------------------------------------------------------------------------------

PARTY_KEYS = ("from", "to", "agent_did", "target_agent_id")
KEPT_KEYS = ("amount", "amount_in", "amount_out", "fee_amount", "fee_type", "transfer_amount", "net_credited", "original_amount", "rate_pct",
             "unit", "source_currency", "dest_currency", "kind", "status", "transaction_id", "transfer_id", "route_id", "swap_id",
             "lock_period_days")
SYSTEM_ACCOUNTS = frozenset({"teg:system:fee_collector", "system"})   # the frame's own accounts: no person behind them
OUTSIDE = "outside party"


def _refusal(status: int, code: str, sentence: str, headers: Optional[Dict[str, str]] = None):
    from .audit_grants import AuditRefusal
    return AuditRefusal(status, code, sentence, headers)


def _one(key: str, v: Any) -> str:
    if isinstance(v, (list, tuple, dict, set)):
        raise _refusal(422, "parameter", f"{key} takes one value")
    s = str(v).strip()
    if len(s) > VALUE_MAX:
        raise _refusal(422, "parameter", f"{key} is at most {VALUE_MAX} characters")
    return s


def _when(key: str, s: Optional[str]) -> Optional[dt.datetime]:
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise _refusal(422, "parameter", f"{key} is an ISO 8601 time")
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _int(key: str, s: Optional[str], default: int, lo: int, hi: int) -> int:
    if s in (None, ""):
        return default
    try:
        n = int(s)
    except ValueError:
        raise _refusal(422, "parameter", f"{key} is a whole number")
    if not lo <= n <= hi:
        raise _refusal(422, "parameter", f"{key} is {lo} to {hi}")
    return n


def validate(read_name: str, params: Optional[Dict[str, Any]], now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """The checked question of one read: its keys from the read's closed list, each value bounded. A read outside QUESTIONS takes none.
    Refused (422) before anything is read; what it returns is what is asked and what the read log keeps."""
    allowed = QUESTIONS.get(read_name, ())
    keys = [str(k) for k in (params or {})]
    unknown = sorted(k for k in keys if k not in allowed)
    if unknown:
        takes = f"{read_name} takes {', '.join(allowed)}" if allowed else f"{read_name} takes no parameters"
        raise _refusal(422, "unknown_parameter", f"{takes}; not {', '.join(k[:40] for k in unknown[:5])}")
    if not allowed:
        return {}
    p = {k: _one(k, (params or {})[k]) for k in keys}
    q: Dict[str, Any] = {}
    now = now or dt.datetime.now(dt.timezone.utc)
    if read_name in WINDOW_MAX:
        try:
            end = min(_when("end", p.get("end")) or now, now)
            start = _when("start", p.get("start")) or end - WINDOW_DEFAULT
        except OverflowError:       # a day before the first that can be written (the default window starts a day before `end`)
            raise _refusal(422, "window", "a time is outside the range the ledger keeps")
        if start >= end:
            raise _refusal(422, "window", "start comes before end")
        if end - start > WINDOW_MAX[read_name]:
            raise _refusal(422, "window", f"a {read_name} window is at most {WINDOW_MAX[read_name].days} days")
        q["start"], q["end"] = start.isoformat(), end.isoformat()
    if read_name == "ledger_search":
        if p.get("event_type"):
            types = list(dict.fromkeys(t.strip() for t in p["event_type"].split(",") if t.strip()))
            if not types or len(types) > EVENT_TYPES_MAX or not all(_EVENT_TYPE.match(t) for t in types):
                raise _refusal(422, "parameter", f"event_type names 1 to {EVENT_TYPES_MAX} event types, comma-separated")
            q["event_type"] = types
        if p.get("transaction_id"):
            if not _ID.match(p["transaction_id"]):
                raise _refusal(422, "parameter", "transaction_id is one transaction's id")
            q["transaction_id"] = p["transaction_id"]
        if p.get("party"):
            if not _DID.match(p["party"]):
                raise _refusal(422, "parameter", "party is one account's DID")
            q["party"] = p["party"]
        q["limit"] = _int("limit", p.get("limit"), LIMIT_DEFAULT, 1, LIMIT_MAX)
        q["offset"] = _int("offset", p.get("offset"), 0, 0, OFFSET_MAX)
        order = p.get("order") or "desc"
        if order not in ("asc", "desc"):
            raise _refusal(422, "parameter", "order is asc or desc")
        q["order"] = order
    if read_name == "ledger_trace":
        txid = p.get("transaction_id") or ""
        if not _ID.match(txid):
            raise _refusal(422, "parameter", "ledger_trace names one transaction_id")
        q["transaction_id"] = txid
    return q


def policy_facts(read_name: str, params: Optional[Dict[str, Any]], question: Optional[Dict[str, Any]], valid: bool) -> Dict[str, Any]:
    """What the policy service checks beside Python (agentvault.audit, the clamp): the keys asked, whether they were valid, the window, the page."""
    q = question or {}
    window = 0
    if q.get("start") and q.get("end"):
        window = int((_when("end", q["end"]) - _when("start", q["start"])).total_seconds())
    return {"ledger_read": read_name in QUESTIONS, "question_keys": sorted(str(k) for k in (params or {})), "question_valid": bool(valid),
            "window_seconds": window, "limit": int(q.get("limit", 0)), "offset": int(q.get("offset", 0))}


# ---- the parties ---------------------------------------------------------------------------------------------------------------------------

OWNED_IN = 500      # DIDs per IN list when the treasuries among a developer's agents are looked up


async def owned_agents(db: Any, developer_id: Any) -> List[Tuple[str, Any]]:
    """V0683 83-GR: the agents a developer owns now, with each one's creation time: the agents they created that are in no organization, or in
    one they own now. An organization's treasury account, its own or one of its listings', counts only while they own that organization: it
    was created in its owner's name, and an organization handed on keeps it. Every developer grant's read covers these and no other agents."""
    from sqlalchemy import select
    from agentvault_registry import models
    rows = [(d, c, o) for (d, c, o) in (await db.execute(select(models.Agent.did, models.Agent.created_at, models.Agent.organization_id).where(
        models.Agent.creator_developer_id == developer_id))).all() if d]
    owned = {str(o) for (o,) in (await db.execute(select(models.Organization.id).where(models.Organization.owner_id == developer_id))).all()}
    dids = sorted({d for (d, _c, _o) in rows})
    treasury_of: Dict[str, set] = {}
    for i in range(0, len(dids), OWNED_IN):
        part = dids[i:i + OWNED_IN]
        for col, org in ((models.Organization.treasury_agent_did, models.Organization.id),
                         (models.ExchangeListing.treasury_agent_did, models.ExchangeListing.organization_id)):
            for (t, o) in (await db.execute(select(col, org).where(col.in_(part)))).all():
                if t:
                    treasury_of.setdefault(str(t), set()).add(str(o))
    return [(d, c) for (d, c, o) in rows
            if (o is None or str(o) in owned) and treasury_of.get(d, set()) <= owned]


class Scope:
    """What a grant's ledger reads concern in one window: the accounts to ask the ledger for, and whether an account is the grant's
    at a moment. A developer's agents and an organization's treasury account are it at every moment; an agent of an organization
    for its own time there (V0691 91-AO, services/org_times)."""

    def __init__(self, always: Iterable[str], spans: Optional[Dict[str, list]] = None) -> None:
        self.always = set(always)
        self.spans = spans or {}
        self.accounts = sorted(self.always | set(self.spans))

    def covers(self, account: str, at: Optional[dt.datetime]) -> bool:
        from agentvault_registry.services import org_times
        return account in self.always or (account in self.spans and org_times.holds(self.spans[account], at))

    def touches(self, evt: Dict[str, Any]) -> bool:
        """Whether one of the event's parties was the grant's when it happened."""
        from agentvault_registry.services import org_times
        at = org_times.aware(evt.get("timestamp"))
        return any(self.covers(p, at) for p in _parties_of(evt))


async def scope_of(db: Any, grant: Any, issuer: Any, start: Optional[str] = None, end: Optional[str] = None) -> Scope:
    """The scope of a grant's reads between two moments (None: open that way): the agents a developer owns now (owned_agents); an
    organization's treasury account, and each agent that belonged to it in that window."""
    if grant.scope_kind == "developer":
        return Scope(d for (d, _c) in await owned_agents(db, issuer.id))
    if grant.scope_kind == "organization":
        from agentvault_registry.services import org_times
        from agentvault_registry.services.org_treasury import resolve_org_treasury_did
        treasury = await resolve_org_treasury_did(db, grant.scope_ref)
        return Scope([treasury] if treasury else [], await org_times.agents_of_organization(db, grant.scope_ref, start, end))
    return Scope([])


async def scope_parties(db: Any, grant: Any, issuer: Any, start: Optional[str] = None, end: Optional[str] = None) -> List[str]:
    """The accounts a grant's ledger reads concern in that window (scope_of)."""
    return (await scope_of(db, grant, issuer, start, end)).accounts


class Names:
    """One answer's names for the parties: the scope's own accounts and the frame's system accounts as they are, every other party
    "outside party N", the same N for the same party within the answer, numbered in the order the answer first shows it. An account
    is the scope's own at the moment of the event that is being named (`at`)."""

    def __init__(self, scope: Any) -> None:
        """`scope`: a Scope, or the accounts that are the scope's at every moment."""
        self.scope = scope if isinstance(scope, Scope) else Scope(scope)
        self.at: Optional[dt.datetime] = None
        self.outside: Dict[str, str] = {}

    def __call__(self, v: Any) -> Any:
        if not isinstance(v, str) or not v or v in SYSTEM_ACCOUNTS or self.scope.covers(v, self.at):
            return v
        if v not in self.outside:
            self.outside[v] = f"{OUTSIDE} {len(self.outside) + 1}"
        return self.outside[v]


def _scalar(v: Any) -> Any:
    if isinstance(v, bool) or isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        return v[:80]
    return None


def project(evt: Dict[str, Any], names: Names) -> Dict[str, Any]:
    """One ledger event as a grant's answer carries it: id, type, time, its parties named, and the closed list of money fields."""
    from agentvault_registry.services import org_times
    names.at = org_times.aware(evt.get("timestamp"))
    data = evt.get("data") if isinstance(evt.get("data"), dict) else {}
    kept: Dict[str, Any] = {}
    for k in KEPT_KEYS:
        if k in data and _scalar(data[k]) is not None:
            kept[k] = _scalar(data[k])
    for k in PARTY_KEYS:
        if isinstance(data.get(k), str) and data[k]:
            kept[k] = names(data[k])
    return {"id": str(evt.get("id", "")), "event_type": evt.get("event_type", ""), "timestamp": evt.get("timestamp", ""),
            "aggregate_id": names(evt.get("aggregate_id", "")), "data": kept}


def _parties_of(evt: Dict[str, Any]) -> set:
    from agentvault_registry.routers import teg_transactions as tt
    return tt._event_parties(evt)


# ---- the store -----------------------------------------------------------------------------------------------------------------------------

async def _search(params: Dict[str, Any], echo: Dict[str, str]) -> List[Dict[str, Any]]:
    """One page of the store's forensic search; refused (503, nothing served) when the store does not answer, or answers without echoing
    every filter it was asked (an older store answers a filter it does not know with every account's events)."""
    from agentvault_registry.routers import teg_transactions as tt
    body = await tt._es_get("/api/v1/forensics/search", params=params)
    if body is None:
        raise _refusal(503, "ledger_unreachable", "the ledger did not answer; nothing was served", {"Retry-After": "30"})
    applied = (body.get("applied_filters") or {}) if isinstance(body, dict) else {}
    if not isinstance(body, dict) or any(applied.get(k) != v for k, v in echo.items()):
        raise _refusal(503, "ledger_unfiltered", "the ledger could not read this grant's accounts alone; nothing was served",
                       {"Retry-After": "300"})
    return [e for e in (body.get("events") or []) if isinstance(e, dict)]


async def _events(scope: Scope, accounts: List[str], start: str, end: str, *, types: Optional[List[str]] = None,
                  txid: Optional[str] = None, order: str = "desc", want: int) -> Tuple[List[Dict[str, Any]], bool]:
    """The scope's events in the window, newest (or oldest) first, each once, at most `want` of them; and whether more exist. The store is
    asked per group of `accounts`, page by page, and the groups' answers merged; every event is checked again here against the
    scope at the moment of the event, whatever the store's filter answered."""
    asked = set(accounts)
    found: Dict[str, Dict[str, Any]] = {}
    more = False
    for i in range(0, len(accounts), PARTIES_PER_READ):
        parties = ",".join(accounts[i:i + PARTIES_PER_READ])
        params: Dict[str, Any] = {"start": start, "end": end, "parties": parties, "order": order}
        echo = {"parties": parties}
        if types:
            params["event_type"] = echo["event_type"] = ",".join(types)
        if txid:
            params["transaction_id"] = echo["transaction_id"] = txid
        offset, got = 0, 0
        while True:
            page = await _search({**params, "limit": PAGE, "offset": offset}, echo)
            for evt in page:
                if not (_parties_of(evt) & asked and scope.touches(evt)):
                    continue
                found.setdefault(str(evt.get("id", "")), evt)
                got += 1
            if len(page) < PAGE:
                break
            if got > want:
                more = True
                break
            offset += PAGE
    rows = sorted(found.values(), key=lambda e: (str(e.get("timestamp") or ""), str(e.get("id", ""))), reverse=(order == "desc"))
    if len(rows) > want:
        more, rows = True, rows[:want]
    return rows, more


def _expanded(names: Iterable[str]) -> List[str]:
    from agentvault_registry.core import ledger_names
    return sorted(ledger_names.expand(names))


# ---- the three reads -----------------------------------------------------------------------------------------------------------------------

async def search(db: Any, grant: Any, issuer: Any, question: Dict[str, Any]) -> Dict[str, Any]:
    """ledger_search: the scope's ledger events in a window (at most 31 days), filtered by type, transaction or one of the scope's accounts."""
    covered = await scope_of(db, grant, issuer, question["start"], question["end"])
    accounts = covered.accounts
    if question.get("party"):
        if question["party"] not in accounts:
            raise _refusal(422, "party_outside_grant", "party names an account this grant does not cover")
        accounts = [question["party"]]
    window = {"start": question["start"], "end": question["end"]}
    if not accounts:
        return {"question": question, "window": window, "events": [], "count": 0, "truncated": False}
    types = _expanded(question["event_type"]) if question.get("event_type") else None
    offset, limit = int(question["offset"]), int(question["limit"])
    rows, more = await _events(covered, accounts, question["start"], question["end"], types=types,
                               txid=question.get("transaction_id"), order=question["order"], want=offset + limit)
    names = Names(covered)
    page = [project(e, names) for e in rows[offset:offset + limit]]
    return {"question": question, "window": window, "events": page, "count": len(page), "truncated": more}


async def trace(db: Any, grant: Any, issuer: Any, question: Dict[str, Any]) -> Dict[str, Any]:
    """ledger_trace: every leg of one transaction, oldest first, when at least one leg is the scope's; the other legs' parties named outside."""
    from agentvault_registry.routers import teg_transactions as tt
    txid = question["transaction_id"]
    body = await tt._es_get(f"/api/v1/forensics/trace/{urllib.parse.quote(txid, safe='')}", params={"limit": TRACE_LIMIT})
    if body is None:
        raise _refusal(503, "ledger_unreachable", "the ledger did not answer; nothing was served", {"Retry-After": "30"})
    legs = [e for e in ((body.get("events") if isinstance(body, dict) else None) or [])
            if isinstance(e, dict) and isinstance(e.get("data"), dict) and str(e["data"].get("transaction_id", "")) == txid]
    scope = await scope_of(db, grant, issuer)
    if not any(scope.touches(e) for e in legs):
        from .audit_grants import NOT_FOUND
        raise _refusal(404, "not_found", NOT_FOUND)     # the same answer as an id that does not exist
    names = Names(scope)
    out = [{**project(e, names), "in_scope": scope.touches(e)} for e in legs]
    return {"question": question, "transaction_id": txid, "events": out, "count": len(out), "truncated": len(legs) >= TRACE_LIMIT}


def _kind(e: Dict[str, Any]) -> str:
    d = e.get("data") if isinstance(e.get("data"), dict) else {}
    return str(d.get("kind", ""))


# the frame-wide scan's five detectors (the event store's /api/v1/forensics/scan), over the scope's own events
_BALANCE_MOVING = ("TokensIssued", "TokensTransferred", "TokensStaked", "TokensUnstaked", "BalanceCorrected", "DisputeSlash",
                   "DisputeCompensationMinted", "TransactionFeeCollected", "RewardsAutoCompounded", "ProjectionSnapshot", "LedgerBalanceChanged")
_FX_REFUNDS = ("FxRouteRefunded", "FxRouteDeadLettered", "FxSwapRefunded")


_GROUPS = {"moving": _BALANCE_MOVING, "lbc": ("LedgerBalanceChanged",), "breach": ("SupplyInvariantBreach",), "fx": _FX_REFUNDS,
           "refunded": ("CrossFrameTransferRefunded",)}


def _detectors() -> Tuple[List[Tuple[str, str, str, Callable[[Dict[str, Any]], bool]]], List[str]]:
    """The five detectors, and every event type they read (each under every name it is stored under)."""
    from agentvault_registry.core import ledger_names
    g = {k: ledger_names.expand(v) for k, v in _GROUPS.items()}
    detectors = [
        ("idem_null_balance_moving", "high", "Balance-moving events with no idempotency key",
         lambda e: e.get("event_type") in g["moving"] and not e.get("idempotency_key")),
        ("ledger_unknown_kind", "info", "Ledger balance changes of unknown or mixed kind",
         lambda e: e.get("event_type") in g["lbc"] and _kind(e) in ("unknown", "mixed")),
        ("supply_breach_events", "warn", "Supply invariant breach events", lambda e: e.get("event_type") in g["breach"]),
        ("fx_refund_deadletter", "info", "FX route and swap refunds and dead letters", lambda e: e.get("event_type") in g["fx"]),
        ("cross_frame_refunded", "info", "Cross-frame transfers refunded", lambda e: e.get("event_type") in g["refunded"]),
    ]
    return detectors, sorted(set().union(*g.values()))


async def findings(db: Any, grant: Any, issuer: Any, question: Dict[str, Any]) -> Dict[str, Any]:
    """ledger_findings: the frame scan's five detectors over the scope's own events in a window of at most 7 days: a count and up to five
    event ids each."""
    scope = await scope_of(db, grant, issuer, question["start"], question["end"])
    detectors, types = _detectors()
    rows, more = ((await _events(scope, scope.accounts, question["start"], question["end"], types=types, want=FINDINGS_CAP))
                  if scope.accounts else ([], False))
    out = []
    for key, severity, title, hit in detectors:
        ids = [str(e.get("id", "")) for e in rows if hit(e)]
        out.append({"key": key, "severity": severity, "title": title, "count": len(ids), "samples": ids[:5]})
    return {"question": question, "window": {"start": question["start"], "end": question["end"]}, "findings": out,
            "events_read": len(rows), "complete": not more}
