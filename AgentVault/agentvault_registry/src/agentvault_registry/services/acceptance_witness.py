"""V0683 83-PB: the agreed test `witnessed`, k of n witnesses (services/acceptance.py holds the agreement, the verdicts and
the gate; this module holds what is particular to witnesses).

The agreement names n witness agents and k (params {k, witnesses}); the work passes when k of them have signed a verdict
`passed` over the delivery standing. A scale, a gate camera or an inspector's agent behind its own proxy is a witness:
it signs a verdict about the delivery, with the key it registered here, and never sends its raw readings.

Who may be a witness, read when the agreement names it, when the witness signs, and again at the step that pays:
- an agent of this registry, neither suspended nor revoked, with a registered signing key;
- unrelated to the poster (and, when it signs, to the worker and the agent paid) and outside their organizations, by the
  related-party rule the attested kind uses (acceptance.independent_of_work); and unrelated to each other witness named;
- holding its own reputation bond: locked or matured (services/reputation_bond.BONDED), never one the treasury backstops
  (that is the treasury's money, so losing it costs the witness nothing), and either matured or holding more than this
  frame's starting grant, so that a new account cannot be a witness for the price of a registration.
A verdict whose witness no longer meets this at the step that pays does not count there.

A bond's release waits while a verdict its holder signed as a witness is inside its dispute window
(WITNESS_DISPUTE_WINDOW_DAYS after the verdict, 30 by default), so a witness cannot leave before a false verdict is found.

Nothing here moves a unit, rules on a dispute or slashes a bond.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional, Tuple

from sqlalchemy import text

KIND = "witnessed"
CHECKER = "witnesses"          # the agreement's checker: {"kind": "witnesses"}
VERDICT_CHECKER = "witness"    # a verdict's checker: {"kind": "witness", "did": <one of the witnesses>}
MAX_WITNESSES = 9
_DID = re.compile(r"^did:[a-z0-9]+:[A-Za-z0-9._:%-]{1,200}$")


def window_days() -> int:
    """How long after a witness's verdict its bond still waits to leave (WITNESS_DISPUTE_WINDOW_DAYS, 30, 1 to 365)."""
    try:
        v = int(str(os.environ.get("WITNESS_DISPUTE_WINDOW_DAYS", "30")).strip())
    except ValueError:
        v = 30
    return min(365, max(1, v))


def params_problems(params: Any) -> List[str]:
    """What is wrong with a witnessed agreement's params ({k, witnesses}), else []."""
    if not isinstance(params, dict):
        return ["params: an object {k, witnesses}"]
    out: List[str] = []
    extra = set(params) - {"k", "witnesses"}
    if extra:
        out.append(f"params: k and witnesses only (not {', '.join(sorted(map(str, extra)))[:120]})")
    w = params.get("witnesses")
    if not isinstance(w, list) or not 1 <= len(w) <= MAX_WITNESSES or not all(isinstance(d, str) and _DID.match(d) for d in w):
        out.append(f"params.witnesses: the witness agents' DIDs, 1 to {MAX_WITNESSES}")
    elif len(set(w)) != len(w):
        out.append("params.witnesses: each witness once")
    k = params.get("k")
    if not isinstance(k, int) or isinstance(k, bool) or k < 1:
        out.append("params.k: how many of the witnesses must sign passed, a whole number from 1")
    elif isinstance(w, list) and k > len(w):
        out.append(f"params.k: at most the number of witnesses ({len(w)})")
    return out


def grant_amount() -> Decimal:
    """This frame's starting grant where it is on (GENESIS_GRANT_ENABLED, GENESIS_GRANT_AMOUNT), else 0: the amount a new
    account is given, which a witness's bond must exceed unless the bond has matured."""
    from ..config import settings
    if not bool(getattr(settings, "GENESIS_GRANT_ENABLED", True)):
        return Decimal("0")
    try:
        return Decimal(str(getattr(settings, "GENESIS_GRANT_AMOUNT", "1000.0")))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


async def bond_problem(db, did: str) -> Optional[str]:
    """None when `did` holds a bond that counts for a witness now, else why not."""
    from .reputation_bond import BONDED, load_bond
    bond = await load_bond(db, did)
    if bond is None or bond.status not in BONDED:
        return "the witness holds no reputation bond (locked or matured): a witness answers for its verdict with its own bond"
    if bond.funded_by == "treasury":
        return "the witness's bond is the treasury's backstop, which costs the witness nothing to lose: it does not count"
    if bond.status != "matured" and Decimal(str(bond.amount or 0)) <= grant_amount():
        return (f"the witness's bond ({bond.amount}) is not matured and not above this registry's starting grant "
                f"({grant_amount()}): a new account's grant could pay it")
    return None


async def witness_problem(db, did: str, rail: str, row: Mapping[str, Any], *, signing: bool) -> Optional[Tuple[str, str]]:
    """None when `did` may witness this work now, else (code, sentence)."""
    from . import acceptance as acc
    st = (await db.execute(text("SELECT status FROM agents WHERE did = :d"), {"d": did})).scalar()
    if st is None:
        return "witness_unknown", f"the witness {did} must be an agent of this registry"
    if str(st).lower() in ("suspended", "revoked"):
        return "witness_held", f"the witness {did} is {st}: a suspended or revoked agent witnesses nothing"
    if not await acc.qr_keys(db, did):
        return "witness_unknown", f"the witness {did} has no registered signing key to sign its verdict with"
    why = await bond_problem(db, did)
    if why:
        return "witness_not_bonded", f"{did}: {why}"
    if not await acc.independent_of_work(db, did, rail, row, signing=signing):
        return "witness_related", (f"the witness {did} is related to a party of this work, or inside an organization that "
                                   "pays for it or is paid for it: a witness has no stake in the answer")
    return None


async def check_named(db, rail: str, row: Mapping[str, Any], params: Mapping[str, Any]) -> None:
    """At the agreement: each witness may witness, and no two are related. Raises AcceptanceRefusal."""
    from . import acceptance as acc
    witnesses = list(params["witnesses"])
    for did in witnesses:
        why = await witness_problem(db, did, rail, row, signing=False)
        if why:
            raise acc.AcceptanceRefusal(409, why[0], why[1])
    for i, a in enumerate(witnesses):
        for b in witnesses[i + 1:]:
            if not await acc._unrelated(db, a, b):
                raise acc.AcceptanceRefusal(409, "witnesses_related", f"the witnesses {a} and {b} are related (one developer "
                                                                      "or one organization): k of n means n independent ones")


def verdict_checker_problem(agreement: Mapping[str, Any], checker: Any) -> Optional[str]:
    """A witness verdict names its witness: {kind: witness, did} with the did among the agreement's witnesses."""
    if not isinstance(checker, dict) or set(checker) != {"kind", "did"} or checker.get("kind") != VERDICT_CHECKER:
        return "a witnessed test's verdict names its witness: checker {kind: witness, did}"
    if checker.get("did") not in (agreement.get("params") or {}).get("witnesses", []):
        return "the verdict names a witness the agreement does not name"
    return None


def _witness_of(v: Mapping[str, Any]) -> Optional[str]:
    c = v.get("checker") if isinstance(v, Mapping) else None
    return c.get("did") if isinstance(c, Mapping) and c.get("kind") == VERDICT_CHECKER else None


def verdicts_on(verdicts: List[Dict[str, Any]], delivery: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """The first verdict of each witness on this delivery (one per witness and delivery)."""
    out: Dict[str, Dict[str, Any]] = {}
    for p in verdicts:
        v = p.get("verdict") or {}
        w = _witness_of(v)
        if delivery and w and v.get("delivery_digest") == delivery and w not in out:
            out[w] = v
    return out


async def tally(db, rail: str, row: Mapping[str, Any], agreement: Mapping[str, Any], verdicts: List[Dict[str, Any]],
                delivery: Optional[str], *, reread: bool = True) -> Dict[str, Any]:
    """The witnesses' verdicts on the delivery standing, each counted only while its witness may still witness (reread:
    the step that pays asks again). outcome: passed when k counted passes stand; failed when so many counted verdicts say
    otherwise that k passes can no longer stand; else None (waiting)."""
    params = agreement.get("params") or {}
    k, witnesses = int(params.get("k") or 0), list(params.get("witnesses") or [])
    on = verdicts_on(verdicts, delivery)
    passed: List[str] = []
    other: List[str] = []
    not_counted: List[Dict[str, str]] = []
    for w in witnesses:
        v = on.get(w)
        if v is None:
            continue
        why = await witness_problem(db, w, rail, row, signing=True) if reread else None
        if why:
            not_counted.append({"witness": w, "why": why[1]})
            continue
        (passed if v.get("outcome") == "passed" else other).append(w)
    outcome = "passed" if k and len(passed) >= k else ("failed" if len(witnesses) - len(other) < k else None)
    return {"k": k, "n": len(witnesses), "passed": passed, "not_passed": other, "not_counted": not_counted,
            "waiting": [w for w in witnesses if w not in on], "outcome": outcome}


def as_verdict(t: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The tally as the gate reads a verdict: passed, failed with its reason, or None while it waits."""
    if t["outcome"] == "passed":
        return {"outcome": "passed"}
    if t["outcome"] == "failed":
        return {"outcome": "failed", "reason": f"{len(t['not_passed'])} of {t['n']} witnesses did not sign passed, so "
                                               f"{t['k']} passes can no longer stand"}
    return None


# ── a witness's bond waits while its verdicts can be disputed ───────────────

_RELEASE_WAIT_SQL = (
    "SELECT MAX(t.created_at) FROM ("
    "SELECT created_at FROM guild_order_events WHERE event_type = 'test_verdict' AND created_at > :since "
    "AND payload->'verdict'->'checker'->>'kind' = 'witness' AND payload->'verdict'->'checker'->>'did' = :d "
    "UNION ALL SELECT created_at FROM contract_events WHERE event_type = 'test_verdict' AND created_at > :since "
    "AND payload->'verdict'->'checker'->>'kind' = 'witness' AND payload->'verdict'->'checker'->>'did' = :d) t")


async def release_waits_until(db, did: str, now: Optional[dt.datetime] = None) -> Optional[dt.datetime]:
    """Until when `did`'s bond waits to leave (its last witness verdict plus the window), or None when it need not."""
    now = now or dt.datetime.now(dt.timezone.utc)
    window = dt.timedelta(days=window_days())
    last = (await db.execute(text(_RELEASE_WAIT_SQL), {"d": did, "since": now - window})).scalar()
    if last is None:
        return None
    last = last if last.tzinfo else last.replace(tzinfo=dt.timezone.utc)
    return last + window if last + window > now else None


# ── what a machine's card shows ──────────────────────────────────────────────

_SUMMARY_SQL = (
    "SELECT e.payload->'verdict'->'checker'->>'did' AS w, e.payload->'verdict'->>'outcome' AS o, e.created_at FROM guild_order_events e "
    "JOIN guild_work_orders g ON g.id = e.order_id WHERE g.worker_did = :m AND e.event_type = 'test_verdict' "
    "AND e.created_at > :since AND e.payload->'verdict'->'checker'->>'kind' = 'witness' "
    "UNION ALL SELECT e.payload->'verdict'->'checker'->>'did', e.payload->'verdict'->>'outcome', e.created_at FROM contract_events e "
    "JOIN contracts c ON c.id = e.contract_id WHERE c.provider_did = :m AND e.event_type = 'test_verdict' "
    "AND e.created_at > :since AND e.payload->'verdict'->'checker'->>'kind' = 'witness'")


async def summary_for_worker(db, worker_did: str, *, days: int = 90, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """The witnesses who signed verdicts on this agent's deliveries in the last `days`: each with its count of verdicts
    and of passes, when it last signed, its name, and whether its bond counts for a witness now (source: registry)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    rows = (await db.execute(text(_SUMMARY_SQL), {"m": worker_did, "since": now - dt.timedelta(days=days)})).all()
    by: Dict[str, Dict[str, Any]] = {}
    for w, o, at in rows:
        if not w:
            continue
        e = by.setdefault(w, {"witness": w, "verdicts": 0, "passed": 0, "last_at": None})
        e["verdicts"] += 1
        e["passed"] += 1 if o == "passed" else 0
        at = at if at is None or at.tzinfo else at.replace(tzinfo=dt.timezone.utc)
        if at is not None and (e["last_at"] is None or at > e["last_at"]):
            e["last_at"] = at
    out = sorted(by.values(), key=lambda e: e["last_at"] or now, reverse=True)[:20]
    names: Dict[str, Optional[str]] = {}
    if out:
        from sqlalchemy import bindparam
        # the name on the witness's card (this registry's own card before a mirrored one, the newest first)
        names = {r[0]: r[1] for r in (await db.execute(text(
            "SELECT DISTINCT ON (agent_did) agent_did, name FROM agent_cards WHERE agent_did IN :d AND is_active "
            "ORDER BY agent_did, (card_data ? 'federation_metadata'), updated_at DESC NULLS LAST").bindparams(
            bindparam("d", expanding=True)), {"d": [e["witness"] for e in out]})).all()}
    for e in out:
        e["name"] = names.get(e["witness"])
        e["bond_counts_now"] = await bond_problem(db, e["witness"]) is None
        e["last_at"] = e["last_at"].isoformat().replace("+00:00", "Z") if e["last_at"] else None
    return {"source": "registry", "days": days, "witnesses": out}


__all__ = ["KIND", "CHECKER", "VERDICT_CHECKER", "MAX_WITNESSES", "window_days", "params_problems", "grant_amount",
           "bond_problem", "witness_problem", "check_named", "verdict_checker_problem", "verdicts_on", "tally", "as_verdict",
           "release_waits_until", "summary_for_worker"]
