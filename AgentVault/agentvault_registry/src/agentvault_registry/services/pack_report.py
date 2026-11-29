"""V0673 73-P6 (order gwo_71dcd65ad177bbf2fd483344; DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md section 3.5; session-lead's work room seq 896):
the `reporting` rule. Every `interval_days` the registry writes the organization a report, signs it with the registry key, and keeps it for the
organization to download; a report a whole interval late reads overdue (a warning, never a refusal).

THE REPORT (`compliance.pack.report`), one per pack whose reporting rule is ENFORCED, each covering the time since the pack's previous report
(the first covers the interval before it). It states: the pack and each of its rules' modes (as stored and as they act on this frame); the
decisions the pack caused in the period (org_compliance_events: counts by rule, rail and outcome) and the approvals that released holds (ids);
the windows on the organization's rooms (its enforced chat window and each hosted room's own timer); the organization's treasury at TPSA-2's
cut (below); the label; and its place in the pack's sequence: its number and the previous report's digest, so a reader holding the reports can
tell one is missing or changed. Everything is an id, never a name.

THE ENVELOPE: services/distribution_report.sign, the registry's card key (EdDSA, kid `<spiffe_id>#<rotation_seq>`, published at
/.well-known/registry-jwks.json): anyone checks it OFFLINE with the published key; one changed byte of the report fails the digest.

THE TREASURY: the organization's treasury account (org_treasury.resolve_org_treasury_did) as the event store folds it at its SETTLED seq
(V0671 71-A4: GET /api/v1/projections/settled-seq, then /supply-at?seq=N&balances=true: the ledger alone, the seq every open transaction has
passed), with the fold's balances root and supply terms, so it can be checked against the auditor's cut at the same seq. Read once per cycle.
When the cut is not served (the store answers 404: SUPPLY_CUT_ENABLED off there, or a store older than V0671), not settled (503) or not
reachable, the section reads `not_measured` with what the store answered: never a figure taken from anywhere else.

THE STATE (each enforced pack): `current` (the next report is not yet due), `due` (past its due time: the worker writes it on its next cycle),
`overdue` (a whole interval past due: a report is missing). A pack never reported reads `due` (nothing records when its rule came into force,
so there is no anchor to call it overdue).

MODES (P1's effective mode, the lower of the frame's and the rule's): enforce writes; shadow writes nothing and counts `would_report`
(compliance_pack_decisions_total, the counter beside the hold's); the frame's off reads nothing. Read-only on money: delta stays 0.
ONE writer of org_compliance_reports: write_report.
"""
from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from . import pack_rules

cp = pack_rules.cp            # the packs are read through pack_rules alone, the one reader (its checker's constants and modes included)

logger = logging.getLogger(__name__)

KIND = "compliance.pack.report"
REPORT_VERSION = 1
RULE = "reporting"
STATES = ("current", "due", "overdue")
CUT_TIMEOUT_S = 10            # how long the store may wait for open transactions before it answers 503 (its own maximum is 30)


def _aware(t: Optional[dt.datetime]) -> Optional[dt.datetime]:
    if t is None:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _iso(t: Optional[dt.datetime]) -> Optional[str]:
    t = _aware(t)
    return t.isoformat() if t else None


def reporting_entries(settings: Any, frame: Optional[str] = None) -> List[pack_rules.RuleEntry]:
    """The organization's packs with a reporting rule at an effective mode, each with a valid interval."""
    return [e for e in pack_rules.rule_entries(settings, RULE, frame=frame)
            if isinstance(e.values.get("interval_days"), int) and e.values["interval_days"] in cp.INTERVALS]


def state_of(last_end: Optional[dt.datetime], interval_days: int, now: dt.datetime) -> Dict[str, Any]:
    """current, due or overdue, with the due and overdue times."""
    if last_end is None:
        return {"state": "due", "due_at": None, "overdue_at": None}
    due = _aware(last_end) + dt.timedelta(days=interval_days)
    overdue = due + dt.timedelta(days=interval_days)
    state = "current" if now < due else ("due" if now < overdue else "overdue")
    return {"state": state, "due_at": due.isoformat(), "overdue_at": overdue.isoformat()}


async def last_report(db: Any, org_id: str, pack: str) -> Any:
    from sqlalchemy import select
    from .. import models
    return (await db.execute(select(models.OrgComplianceReport)
                             .where(models.OrgComplianceReport.org_id == org_id, models.OrgComplianceReport.pack == pack)
                             .order_by(models.OrgComplianceReport.number.desc()).limit(1))).scalars().first()


# ── the cut ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


async def _cut_get(path: str, params: Dict[str, Any]) -> Tuple[Optional[int], Any]:
    """(status, body) of one GET to this registry's event store, with its key; (None, the error's class) when it cannot be reached."""
    import httpx
    from ..es_ssl_helper import get_httpx_verify
    from ..routers.teg_transactions import EVENT_STORE_KEY, EVENT_STORE_URL
    try:
        async with httpx.AsyncClient(timeout=CUT_TIMEOUT_S + 5.0, verify=get_httpx_verify()) as client:
            r = await client.get(f"{EVENT_STORE_URL}{path}", params=params, headers={"X-Internal-Key": EVENT_STORE_KEY})
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None
    except Exception as e:  # noqa: BLE001 - an unreachable store is a state of the cut, never a failed report
        return None, type(e).__name__


def _why(path: str, status: Optional[int], body: Any) -> str:
    if status is None:
        return f"the event store could not be reached ({body})"
    if status == 404:
        return (f"the event store does not serve TPSA-2's cut ({path} answered 404: SUPPLY_CUT_ENABLED is off there, or the store is older "
                f"than V0671)")
    if status == 503:
        return f"a transaction was still open when the store's wait for the settled seq ended ({path} answered 503)"
    detail = body.get("detail") if isinstance(body, dict) else None
    return f"the event store refused the cut ({path} answered {status}{': ' + str(detail) if detail else ''})"


async def read_cut() -> Dict[str, Any]:
    """TPSA-2's cut, read once per cycle: the settled seq and every account's balance folded at it, or not_measured with why."""
    st, body = await _cut_get("/api/v1/projections/settled-seq", {"timeout_s": CUT_TIMEOUT_S})
    if st != 200 or not isinstance(body, dict) or not isinstance(body.get("settled_seq"), int):
        return {"state": "not_measured", "why": _why("settled-seq", st, body)}
    n = body["settled_seq"]
    st, body = await _cut_get("/api/v1/projections/supply-at", {"seq": n, "balances": "true", "timeout_s": CUT_TIMEOUT_S})
    if st != 200 or not isinstance(body, dict) or not isinstance(body.get("balances"), list):
        return {"state": "not_measured", "why": _why("supply-at", st, body), "settled_seq": n}
    return {"state": "measured", "method": body.get("method"), "as_of_event_seq": body.get("as_of_event_seq", n),
            "balances_root": body.get("balances_root"), "total_circulating": body.get("total_circulating"),
            "net_supply": body.get("net_supply"), "delta": body.get("delta"),
            "balances": {b.get("account"): (str(b.get("liquid", "0")), str(b.get("staked", "0"))) for b in body["balances"]}}


async def treasury_section(db: Any, org_id: str, cut: Dict[str, Any]) -> Dict[str, Any]:
    from .org_treasury import org_treasury_source, resolve_org_treasury_did
    did = await resolve_org_treasury_did(db, org_id)
    if not did:
        return {"state": "no_account", "why": "the organization holds no treasury account"}
    source = await org_treasury_source(db, org_id)
    if cut.get("state") != "measured":
        return {"state": "not_measured", "account": did, "source": source, "why": cut.get("why")}
    liquid, staked = cut["balances"].get(did, ("0", "0"))          # an account the ledger never moved holds nothing at the cut
    return {"state": "measured", "method": cut.get("method"), "account": did, "source": source,
            "as_of_event_seq": cut.get("as_of_event_seq"), "liquid": liquid, "staked": staked,
            "total": pack_rules.plain(Decimal(liquid) + Decimal(staked)),
            "ledger": {"balances_root": cut.get("balances_root"), "total_circulating": cut.get("total_circulating"),
                       "net_supply": cut.get("net_supply"), "delta": cut.get("delta")}}


# ── the sections ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


def rules_section(pack_body: Dict[str, Any], frame: str) -> List[Dict[str, Any]]:
    # V0677 77-A11: the effective mode under the rule's own ceiling (agreed_tests acts at most as agreed tests' switch lets it), never above what it does
    return [{"rule": r, "mode": cp.rule_mode(pack_body[r]), "effective": cp.effective_mode_for(r, pack_body[r], frame)}
            for r in cp.RULES if isinstance(pack_body.get(r), dict)]


async def decisions_section(db: Any, org_id: str, pack: str, start: dt.datetime, end: dt.datetime) -> Dict[str, Any]:
    from sqlalchemy import func, select
    from .. import models
    E = models.OrgComplianceEvent
    where = (E.org_id == org_id, E.pack == pack, E.at >= start, E.at < end)
    counts = (await db.execute(select(E.rule, E.rail, E.outcome, func.count()).where(*where)
                               .group_by(E.rule, E.rail, E.outcome))).all()
    approvals = (await db.execute(select(E.approval_id).where(*where, E.outcome == "released", E.approval_id.isnot(None))
                                  .distinct())).scalars().all()
    return {"counts": sorted(({"rule": r, "rail": rail, "outcome": o, "count": int(n)} for r, rail, o, n in counts),
                             key=lambda c: (c["rule"], c["rail"] or "", c["outcome"])),
            "released_approvals": sorted(approvals)}


async def rooms_section(db: Any, org_id: str, frame: str) -> Dict[str, Any]:
    from sqlalchemy import text
    window = next((w for w in await pack_rules.chat_windows(db, frame) if w["org_id"] == org_id), None)
    enforced = window["hours"] if window and window["mode"] == "enforce" else None
    rows = (await db.execute(text(
        "SELECT id, retention_hours FROM conversations WHERE org_id = :o AND host_registry IS NULL AND kind = ANY(:k) ORDER BY id"),
        {"o": org_id, "k": list(pack_rules.CHAT_KINDS)})).all()
    rooms = []
    for rid, own in rows:
        limits = [h for h in (own, enforced) if h is not None]
        rooms.append({"room": str(rid), "own_hours": own, "effective_hours": min(limits) if limits else None})
    return {"pack_window": ({"hours": window["hours"], "mode": window["mode"], "pack": window["pack"]} if window else None),
            "rooms": rooms}


# ── the one writer ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


async def write_report(db: Any, *, org: Any, settings: Any, entry: pack_rules.RuleEntry, cut: Dict[str, Any], frame: str,
                       now: dt.datetime) -> Any:
    """Write the pack's next report if it is due, signed; None when it is not yet due. Flushes, never commits (the caller's transaction).
    A second writer of the same report fails the (org, pack, number) unique constraint, so a report is never written twice."""
    from .. import models
    from . import distribution_report as dr
    org_id = str(org.id)
    interval = int(entry.values["interval_days"])
    last = await last_report(db, org_id, entry.pack)
    if last is not None and now < _aware(last.period_end) + dt.timedelta(days=interval):
        return None
    start = _aware(last.period_end) if last is not None else now - dt.timedelta(days=interval)
    number = (last.number + 1) if last is not None else 1
    pack_body = pack_rules.packs_of(settings).get(entry.pack, {})
    treasury = await treasury_section(db, org_id, cut)
    body = {
        "kind": KIND,
        "report_version": REPORT_VERSION,
        "organization": org_id,
        "pack": entry.pack,
        "label": entry.values.get("label"),
        "number": number,
        "previous": ({"number": last.number, "digest": last.digest} if last is not None else None),
        "interval_days": interval,
        "period": {"start": _iso(start), "end": _iso(now)},
        "issued_at": _iso(now),
        "frame_mode": frame,
        "rules": rules_section(pack_body, frame),
        "decisions": await decisions_section(db, org_id, entry.pack, start, now),
        "rooms": await rooms_section(db, org_id, frame),
        "treasury": treasury,
    }
    envelope = await dr.sign(db, KIND, f"organization:{org_id}/pack:{entry.pack}/report:{number}", body)
    row = models.OrgComplianceReport(org_id=org_id, pack=entry.pack, number=number, interval_days=interval, period_start=start,
                                     period_end=now, settled_seq=(treasury.get("as_of_event_seq") if treasury.get("state") == "measured" else None),
                                     digest=envelope["digest"], envelope=envelope)
    db.add(row)
    await db.flush()
    return row


async def run_cycle(now: Optional[dt.datetime] = None, frame: Optional[str] = None) -> Dict[str, Any]:
    """One cycle of the report worker: every organization whose packs carry a reporting rule; each due enforced pack gets its report, each
    due shadow pack is counted. The cut is read once, and only when a report is written. Each report commits on its own session."""
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from .. import models
    from ..database import get_db_context
    f = frame if frame in cp.FRAME_MODES else cp.frame_mode()
    out: Dict[str, Any] = {"frame": f, "written": [], "would_report": [], "skipped": []}
    if f == "off":
        return out
    now = now or dt.datetime.now(dt.timezone.utc)
    async with get_db_context() as db:
        orgs = (await db.execute(text(
            "SELECT id, settings FROM organizations WHERE is_active = true AND CAST(settings AS TEXT) LIKE '%interval_days%' ORDER BY id"))).all()
    cut: Optional[Dict[str, Any]] = None
    for org_id, settings in orgs:
        for entry in reporting_entries(settings, frame=f):
            async with get_db_context() as db:
                last = await last_report(db, str(org_id), entry.pack)
            st = state_of(last.period_end if last is not None else None, int(entry.values["interval_days"]), now)
            if st["state"] == "current":
                continue
            if entry.mode != "enforce":
                pack_rules.count_decision(RULE, "would_report")
                out["would_report"].append({"org_id": str(org_id), "pack": entry.pack})
                continue
            if cut is None:
                cut = await read_cut()
            try:
                async with get_db_context() as db:
                    org = await db.get(models.Organization, org_id)
                    row = await write_report(db, org=org, settings=settings, entry=entry, cut=cut, frame=f, now=now)
                    if row is None:
                        continue
                    await db.commit()
                    pack_rules.count_decision(RULE, "reported")
                    out["written"].append({"org_id": str(org_id), "pack": entry.pack, "number": row.number, "digest": row.digest,
                                           "treasury": row.envelope["report"]["treasury"]["state"]})
                # V0674 74-RC: the report's card in the organization's room (an existing room with chat on only; once; best effort), on its own
                # session after the report committed, so a card that fails never touches the report
                from .compliance_report_card import post_report_card
                async with get_db_context() as cdb:
                    await post_report_card(cdb, row)
            except IntegrityError:
                out["skipped"].append({"org_id": str(org_id), "pack": entry.pack, "why": "another writer wrote this report first"})
            except Exception as e:  # noqa: BLE001 - one organization's report never stops the others'
                logger.error("[PackReport] report for %s/%s failed: %s", org_id, entry.pack, e, exc_info=True)
                out["skipped"].append({"org_id": str(org_id), "pack": entry.pack, "why": type(e).__name__})
    return out


# ── the reader (the organization's page, 73-P8) ──────────────────────────────────────────────────────────────────────────────────────────


def summary(row: Any) -> Dict[str, Any]:
    return {"id": row.id, "pack": row.pack, "number": row.number, "interval_days": row.interval_days,
            "period_start": _iso(row.period_start), "period_end": _iso(row.period_end), "settled_seq": row.settled_seq,
            "digest": row.digest, "created_at": _iso(row.created_at)}


async def organization_reports(db: Any, org: Any, *, limit: int = 50, frame: Optional[str] = None,
                               now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Each pack with a reporting rule (its mode, interval, label and state) and the organization's reports, newest first."""
    from sqlalchemy import select
    from .. import models
    f = frame if frame in cp.FRAME_MODES else cp.frame_mode()
    now = now or dt.datetime.now(dt.timezone.utc)
    org_id = str(org.id)
    packs = []
    for entry in reporting_entries(org.settings, frame=f):
        last = await last_report(db, org_id, entry.pack)
        item = {"pack": entry.pack, "mode": entry.mode, "interval_days": entry.values["interval_days"], "label": entry.values.get("label"),
                "last": summary(last) if last is not None else None}
        if entry.mode == "enforce":
            item.update(state_of(last.period_end if last is not None else None, int(entry.values["interval_days"]), now))
        else:
            item.update({"state": "shadow", "due_at": None, "overdue_at": None})
        packs.append(item)
    rows = (await db.execute(select(models.OrgComplianceReport).where(models.OrgComplianceReport.org_id == org_id)
                             .order_by(models.OrgComplianceReport.created_at.desc(), models.OrgComplianceReport.id.desc())
                             .limit(limit))).scalars().all()
    return {"org_id": org_id, "frame_mode": f, "packs": packs, "reports": [summary(r) for r in rows]}


async def report_envelope(db: Any, org_id: str, report_id: int) -> Optional[Dict[str, Any]]:
    from .. import models
    row = await db.get(models.OrgComplianceReport, report_id)
    if row is None or str(row.org_id) != str(org_id):
        return None
    return row.envelope
