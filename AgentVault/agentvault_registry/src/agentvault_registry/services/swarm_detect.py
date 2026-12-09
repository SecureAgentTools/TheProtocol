"""V0683 83-SW: patterns across many accounts in this frame's payments, read in windows (no I/O here).

The swarm scanner (background_tasks/swarm_scanner.py) reads this frame's payments from its own ledger into payer -> payee
flows, and asks this module what they show. Two patterns, each a detector with a version:

  fanin  many small payments into one account: within one window, at least `min_payers` different accounts of at
         least `min_owners` different owners paid the same account; the middle payment is small for this frame; and at
         least `min_new_share` of the payers are new here or were quiet before the window.
  peel   a fast pass-through chain: a payment, and from the account that received it another payment of most of it
         (at least `forward_share`) within `hop_seconds`, and so on for at least `min_hops` payments. An FX swap is one
         payment from its sender to its receiver (the scanner reads it so, from the swap's own record).

A finding is a flag for a person; nothing here or in the scanner acts on an account. What is small and what is new are
read from this frame's own traffic, each between a floor and a ceiling (calibrate()). Accounts the frame's system uses,
canaries and the exclusions a person added never count, and a payment matched to a delivery (an A2A settlement, a Guild
or contract payout) is not part of a pattern.
"""
from __future__ import annotations

import copy
import datetime as _dt
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

DETECTOR_VERSIONS: Dict[str, int] = {"fanin": 1, "peel": 1}

TITLES: Dict[str, str] = {
    "fanin": "Many small payments into one account",
    "peel": "Fast pass-through chain",
}

# The settings in force when no version was saved; a saved version holds only what it changes (merged over these).
DEFAULTS: Dict[str, Any] = {
    "small": {"percentile": 0.10, "floor": "0.01", "ceiling": "1", "lookback_days": 7, "min_samples": 200},
    "new": {"newest_share": 0.05, "hours_floor": 2, "hours_ceiling": 48, "quiet_days": 7, "quiet_max_flows": 2},
    "fanin": {"windows": [60, 900, 3600], "min_payers": 20, "min_owners": 2, "min_new_share": 0.5,
              "high_payers": 60},
    "peel": {"window_seconds": 900, "hop_seconds": 120, "min_hops": 4, "forward_share": 0.8, "min_amount": "1",
             "high_hops": 6, "high_amount": "1000"},
    "retention_days": 8,
}

# (section, key) -> (kind, low, high): the shape every saved setting must have
_SHAPE: Dict[Tuple[str, str], Tuple[str, float, float]] = {
    ("small", "percentile"): ("float", 0.01, 0.5),
    ("small", "floor"): ("decimal", 0, 1e12),
    ("small", "ceiling"): ("decimal", 0, 1e12),
    ("small", "lookback_days"): ("int", 1, 30),
    ("small", "min_samples"): ("int", 1, 1_000_000),
    ("new", "newest_share"): ("float", 0.001, 0.5),
    ("new", "hours_floor"): ("float", 0, 24 * 30),
    ("new", "hours_ceiling"): ("float", 0, 24 * 30),
    ("new", "quiet_days"): ("int", 1, 30),
    ("new", "quiet_max_flows"): ("int", 0, 1000),
    ("fanin", "min_payers"): ("int", 2, 100_000),
    ("fanin", "min_owners"): ("int", 1, 100_000),
    ("fanin", "min_new_share"): ("float", 0, 1),
    ("fanin", "high_payers"): ("int", 2, 1_000_000),
    ("peel", "window_seconds"): ("int", 30, 3600),
    ("peel", "hop_seconds"): ("int", 1, 3600),
    ("peel", "min_hops"): ("int", 2, 50),
    ("peel", "forward_share"): ("float", 0.01, 1),
    ("peel", "min_amount"): ("decimal", 0, 1e12),
    ("peel", "high_hops"): ("int", 2, 100),
    ("peel", "high_amount"): ("decimal", 0, 1e15),
}


class ConfigError(ValueError):
    """A setting that is not one of the scanner's, or not of its shape."""


def merged_config(saved: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The settings in force: the defaults with a saved version's changes over them (validated)."""
    cfg = copy.deepcopy(DEFAULTS)
    for section, values in (validate_changes(saved or {})).items():
        if isinstance(values, dict):
            cfg[section].update(values)
        else:
            cfg[section] = values
    return cfg


def validate_changes(changes: Dict[str, Any]) -> Dict[str, Any]:
    """`changes` checked against the scanner's settings: every key one of them, every value of its shape and range.
    Returns the changes normalised (decimals as strings); raises ConfigError naming the first that is not."""
    if not isinstance(changes, dict):
        raise ConfigError("the settings must be an object")
    out: Dict[str, Any] = {}
    for section, values in changes.items():
        if section == "retention_days":
            out[section] = _check("int", 2, 60, values, "retention_days")
            continue
        if section == "fanin" and isinstance(values, dict) and "windows" in values:
            w = values["windows"]
            if not (isinstance(w, list) and 1 <= len(w) <= 6 and all(isinstance(x, int) and 30 <= x <= 86400 for x in w)):
                raise ConfigError("fanin.windows must be 1 to 6 whole seconds, each 30 to 86400")
        if section not in DEFAULTS or not isinstance(DEFAULTS[section], dict) or not isinstance(values, dict):
            raise ConfigError(f"'{section}' is not one of the scanner's settings")
        sec: Dict[str, Any] = {}
        for key, value in values.items():
            if section == "fanin" and key == "windows":
                sec[key] = sorted(set(value))
                continue
            shape = _SHAPE.get((section, key))
            if shape is None:
                raise ConfigError(f"'{section}.{key}' is not one of the scanner's settings")
            sec[key] = _check(shape[0], shape[1], shape[2], value, f"{section}.{key}")
        out[section] = sec
    for section, lo, hi in (("small", "floor", "ceiling"), ("new", "hours_floor", "hours_ceiling")):
        merged = {**DEFAULTS[section], **out.get(section, {})}
        if Decimal(str(merged[lo])) > Decimal(str(merged[hi])):
            raise ConfigError(f"{section}.{lo} is above {section}.{hi}")
    return out


def _check(kind: str, low: float, high: float, value: Any, name: str) -> Any:
    try:
        if kind == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError
            v: Any = value
        elif kind == "float":
            if isinstance(value, bool):
                raise ValueError
            v = float(value)
        else:
            v = Decimal(str(value))
            if not v.is_finite():
                raise ValueError
    except (ValueError, TypeError, InvalidOperation):
        raise ConfigError(f"{name} must be a {'whole number' if kind == 'int' else 'number'}")
    if not (Decimal(str(low)) <= Decimal(str(v)) <= Decimal(str(high))):
        raise ConfigError(f"{name} must be between {low} and {high}")
    return str(v) if kind == "decimal" else v


# ── accounts ───────────────────────────────────────────────────────────────────────────────────────────────────────

def is_system_account(account: str, treasury_did: str = "") -> bool:
    """An account the frame's own machinery uses, never a member's: a name that is not a DID (the fee collector, the
    FX reserve and router, the escrow movers, the gateway), the treasury's DID, and any DID naming a TEG system account."""
    a = (account or "").strip()
    if not a.startswith("did:"):
        return True
    if treasury_did and a == treasury_did:
        return True
    return any(part.startswith("teg_system") for part in a.split(":")[2:])


# ── flows ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Flow:
    seq: int
    at: _dt.datetime
    payer: str
    payee: str
    amount: Decimal
    transaction_id: Optional[str] = None
    swap_id: Optional[str] = None
    amount_out: Optional[Decimal] = None
    unit_out: Optional[str] = None


def _dec(v: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _ts(v: Any) -> Optional[_dt.datetime]:
    if isinstance(v, _dt.datetime):
        t = v
    else:
        try:
            t = _dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    return t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)


def flow_from_event(event: Dict[str, Any], transfer_names: Iterable[str], treasury_did: str = "") -> Optional[Flow]:
    """The payment one ledger event records, as a flow; None when it is none the scanner reads: another event, a payment
    with a system account on either side, to itself, of no amount, or without a time or a sequence number."""
    name = event.get("event_type")
    data = event.get("data") or {}
    seq, at = event.get("seq"), _ts(event.get("timestamp"))
    if not isinstance(seq, int) or at is None or not isinstance(data, dict):
        return None
    payer, payee = str(data.get("from") or ""), str(data.get("to") or "")
    if name in set(transfer_names):
        amount, extra = _dec(data.get("amount")), {}
        tid = data.get("transaction_id")
        extra["transaction_id"] = str(tid) if tid else None
    elif name == "FxSwapSettled":
        amount = _dec(data.get("amount_in"))
        extra = {"swap_id": str(data.get("swap_id") or "") or None, "amount_out": _dec(data.get("amount_out")),
                 "unit_out": str(data.get("dest_currency") or "") or None}
    else:
        return None
    if amount is None or amount <= 0 or not payer or not payee or payer == payee:
        return None
    if is_system_account(payer, treasury_did) or is_system_account(payee, treasury_did):
        return None
    return Flow(seq=seq, at=at, payer=payer, payee=payee, amount=amount, **extra)


# ── what is small and new here ─────────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Calibration:
    small_amount: Decimal
    new_hours: float
    basis: Dict[str, Any]


def calibrate(amount_at_percentile: Optional[Decimal], n_amounts: int, newest_age_hours: Optional[float], n_agents: int,
              cfg: Dict[str, Any]) -> Calibration:
    """What counts as a small payment and as a new account on this frame: the frame's own reading (a percentile of its
    recent payments; the age of its newest accounts), held between the settings' floor and ceiling. Too few payments
    or accounts to read take the floor (the reading that finds the least)."""
    sm, nw = cfg["small"], cfg["new"]
    floor, ceiling = Decimal(str(sm["floor"])), Decimal(str(sm["ceiling"]))
    if amount_at_percentile is None or n_amounts < int(sm["min_samples"]):
        small, small_from = floor, f"floor (only {n_amounts} payments to read, {sm['min_samples']} needed)"
    else:
        small = min(max(amount_at_percentile, floor), ceiling)
        small_from = ("percentile" if small == amount_at_percentile else
                      ("floor" if small == floor else "ceiling"))
    h_floor, h_ceiling = float(nw["hours_floor"]), float(nw["hours_ceiling"])
    if newest_age_hours is None or n_agents < 20:
        hours, hours_from = h_floor, f"floor (only {n_agents} accounts to read)"
    else:
        hours = min(max(newest_age_hours, h_floor), h_ceiling)
        hours_from = "newest share" if hours == newest_age_hours else ("floor" if hours == h_floor else "ceiling")
    basis = {"payments_read": n_amounts, "percentile": sm["percentile"],
             "amount_at_percentile": None if amount_at_percentile is None else str(amount_at_percentile),
             "small_from": small_from, "small_floor": str(floor), "small_ceiling": str(ceiling),
             "accounts_read": n_agents, "newest_share": nw["newest_share"], "newest_age_hours": newest_age_hours,
             "new_from": hours_from, "new_hours_floor": h_floor, "new_hours_ceiling": h_ceiling}
    return Calibration(small_amount=small, new_hours=hours, basis=basis)


# ── findings ───────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Finding:
    detector: str
    subject: str
    severity: str
    count: int
    window_seconds: int
    first_payment_at: _dt.datetime
    evidence: Dict[str, Any] = field(default_factory=dict)
    amount: Optional[Decimal] = None

    @property
    def key(self) -> str:
        return f"swarm:{self.detector}:{self.subject}"

    @property
    def title(self) -> str:
        return TITLES[self.detector]

    @property
    def version(self) -> int:
        return DETECTOR_VERSIONS[self.detector]


@dataclass
class Accounts:
    """What the scanner knows of the accounts in a window. `owner`: the developer who registered each local agent;
    `new`: the local agents new here or quiet before the window; `left_out`: accounts that never count (canaries, the
    exclusions); `delivered`: transaction ids matched to a delivery."""
    owner: Dict[str, int] = field(default_factory=dict)
    new: Set[str] = field(default_factory=set)
    left_out: Set[str] = field(default_factory=set)
    delivered: Set[str] = field(default_factory=set)
    new_reason: Dict[str, str] = field(default_factory=dict)


def _counted(flows: Iterable[Flow], acc: Accounts, start: _dt.datetime, end: _dt.datetime) -> List[Flow]:
    return [f for f in flows
            if start < f.at <= end and f.payer not in acc.left_out and f.payee not in acc.left_out
            and not (f.transaction_id and f.transaction_id in acc.delivered)]


def detect_fanin(flows: Sequence[Flow], acc: Accounts, *, end: _dt.datetime, window_seconds: int,
                 small_amount: Decimal, cfg: Dict[str, Any]) -> List[Finding]:
    """Many small payments into one account within `window_seconds` ending at `end` (see the module docstring)."""
    fc = cfg["fanin"]
    start = end - _dt.timedelta(seconds=window_seconds)
    into: Dict[str, List[Flow]] = {}
    for f in _counted(flows, acc, start, end):
        into.setdefault(f.payee, []).append(f)
    out: List[Finding] = []
    for sink, got in into.items():
        payers = sorted({f.payer for f in got})
        if len(payers) < int(fc["min_payers"]):
            continue
        middle = median([f.amount for f in got])
        if middle > small_amount:
            continue
        owners = {acc.owner[p] for p in payers if p in acc.owner}
        if len(owners) < int(fc["min_owners"]):
            continue
        new = [p for p in payers if p in acc.new]
        share = len(new) / len(payers)
        if share < float(fc["min_new_share"]):
            continue
        total = sum((f.amount for f in got), Decimal("0"))
        first: Dict[str, Flow] = {}
        for f in sorted(got, key=lambda x: (x.at, x.seq)):
            first.setdefault(f.payer, f)
        sample = [{"payer": p, "owner": acc.owner.get(p), "new": acc.new_reason.get(p),
                   "first_at": first[p].at.isoformat(), "amount": str(first[p].amount)}
                  for p in sorted(first, key=lambda x: (first[x].at, x))[:25]]
        out.append(Finding(
            detector="fanin", subject=sink,
            severity="high" if len(payers) >= int(fc["high_payers"]) else "warn",
            count=len(payers), window_seconds=window_seconds, first_payment_at=min(f.at for f in got), amount=total,
            evidence={"window_seconds": window_seconds, "window_start": start.isoformat(), "window_end": end.isoformat(),
                      "payments": len(got), "payers": len(payers), "owners": len(owners), "new_payers": len(new),
                      "new_share": round(share, 3), "middle_amount": str(middle), "total": str(total),
                      "small_amount": str(small_amount), "payers_sample": sample}))
    return out


def detect_peel(flows: Sequence[Flow], acc: Accounts, *, end: _dt.datetime, cfg: Dict[str, Any]) -> List[Finding]:
    """Fast pass-through chains that end within the peel window ending at `end` (see the module docstring)."""
    pc = cfg["peel"]
    window, hop = int(pc["window_seconds"]), _dt.timedelta(seconds=int(pc["hop_seconds"]))
    share, least = Decimal(str(pc["forward_share"])), Decimal(str(pc["min_amount"]))
    start = end - _dt.timedelta(seconds=window)
    usable = sorted((f for f in _counted(flows, acc, start, end) if f.amount >= least), key=lambda x: (x.at, x.seq))
    out_of: Dict[str, List[Flow]] = {}
    for f in usable:
        out_of.setdefault(f.payer, []).append(f)

    def nexts(f: Flow) -> List[Flow]:
        return [g for g in out_of.get(f.payee, ())
                if f.at < g.at <= f.at + hop and g.amount >= share * f.amount and g.seq != f.seq]

    budget = [int(pc.get("search_budget", 50_000))]    # steps one detection may take; an exhausted search says so

    def chain_from(f: Flow, seen: Tuple[str, ...]) -> List[Flow]:
        best: List[Flow] = [f]
        for g in nexts(f):
            if budget[0] <= 0:
                break
            budget[0] -= 1
            if g.payee in seen:
                continue
            tail = chain_from(g, seen + (g.payee,))
            if len(tail) + 1 > len(best):
                best = [f] + tail
        return best

    has_before = {g.seq for f in usable for g in nexts(f)}
    found: Dict[str, Finding] = {}
    for f in usable:
        if f.seq in has_before:       # it continues an earlier payment: its chain is reported from that one's head
            continue
        chain = chain_from(f, (f.payer, f.payee))
        hops = len(chain)
        if hops < int(pc["min_hops"]):
            continue
        moved = chain[0].amount
        severity = "high" if (hops >= int(pc["high_hops"]) or moved >= Decimal(str(pc["high_amount"]))) else "warn"
        seconds = (chain[-1].at - chain[0].at).total_seconds()
        ev = {"window_seconds": window, "window_start": start.isoformat(), "window_end": end.isoformat(),
              "hops": hops, "seconds": seconds, "first_amount": str(moved), "last_amount": str(chain[-1].amount),
              "chain": [{"payer": g.payer, "payee": g.payee, "amount": str(g.amount), "at": g.at.isoformat(),
                         "owner": acc.owner.get(g.payer),
                         **({"fx_swap": g.swap_id, "amount_out": str(g.amount_out), "unit_out": g.unit_out}
                            if g.swap_id else {})} for g in chain]}
        prior = found.get(f.payer)
        if prior is None or hops > prior.count:
            found[f.payer] = Finding(detector="peel", subject=f.payer, severity=severity, count=hops,
                                     window_seconds=window, first_payment_at=chain[0].at, evidence=ev, amount=moved)
    if budget[0] <= 0:
        for fnd in found.values():
            fnd.evidence["search_cut_short"] = True
    return list(found.values())


def describe(f: Finding) -> str:
    """One line for the inbox's detail column, in the console's plain words."""
    e = f.evidence
    if f.detector == "fanin":
        return (f"{e['payers']} accounts of {e['owners']} owners paid this account {e['payments']} times within "
                f"{e['window_seconds']} s; the middle payment {e['middle_amount']} (small here: up to "
                f"{e['small_amount']}); {e['new_payers']} of the payers new here or quiet before.")
    return (f"{e['hops']} payments in {e['seconds']:.0f} s, each passing on most of what the last one brought, from "
            f"{e['first_amount']} to {e['last_amount']}.")


def windows_due(last_run: Dict[int, _dt.datetime], now: _dt.datetime, windows: Sequence[int]) -> List[int]:
    """The fan-in windows to read now: each at most every quarter of its own length (never the same window again
    within its first quarter), the shortest at every cycle."""
    due = []
    for w in sorted(windows):
        prev = last_run.get(w)
        if prev is None or (now - prev).total_seconds() >= w / 4:
            due.append(w)
    return due
