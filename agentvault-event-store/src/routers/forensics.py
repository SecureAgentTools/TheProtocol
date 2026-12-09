"""routers/forensics.py — Ledger Forensics read API (2026-06-19).

Server-side payload search / txid trace / detector scan over the 88M-row
`events` table, for the registry's /admin/forensics console. STRICTLY read-only.

Safety model (88M rows, shared loaded host):
  * Every browsing query is anchored on a MANDATORY bounded `timestamp` window
    (rides the existing idx_timestamp) — no unbounded scans. Max span enforced.
  * txid trace rides the existing idx_events_data_txid ((data->>'transaction_id')).
  * Per-statement `SET LOCAL statement_timeout` caps any runaway.
  * Hard row caps on every endpoint.
  * No new index is required (the heavy GIN-on-data is deliberately deferred to a
    low-load window; arbitrary payload-containment search is intentionally NOT
    offered here so nothing can seq-scan).

Auth: only this frame's own services (V0682 82-S3, F6): the internal key, or an origin certificate of this
frame's own trust domain through its terminator (es_auth.is_origin) — the registry proxies here with X-Internal-Key.
A peer frame, an operator or a federation licence authenticates on this store (the events router's dependency) and
keeps export, which replication and the reactors' polling read, but is refused here with a 403.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Security
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..database.connection import get_db
from ..models.db_models import EventModel
from .. import ledger_names
from ..es_auth import is_origin
from .events import verify_event_auth

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/forensics", tags=["forensics"])

OWN_FRAME_ONLY = ("Forensic search, trace and scan answer only this frame's own services; a peer frame, an operator or "
                  "a federation licence keeps export (/api/v1/events/export) for replication")


async def require_own_frame(auth_context: Dict = Security(verify_event_auth)) -> Dict:
    """V0682 82-S3 (F6): the forensic routes answer only this frame's own services (es_auth.is_origin).

    Every caller verify_event_auth admits used to be answered here: a peer frame's registry or TEG, an operator, a
    registered federation operator, a licence. Export already gives a peer what replication needs; search, trace and
    scan add query power over this whole ledger that nobody decided to give, so they stay with the frame's own console,
    which reaches them through the frame's own registry.
    """
    if not is_origin(auth_context):
        logger.warning(
            "[Auth] REFUSED a forensic read from a caller that is not this frame's own service: %s (%s)",
            (auth_context or {}).get("spiffe_id") or (auth_context or {}).get("operator"),
            (auth_context or {}).get("auth_type"),
        )
        raise HTTPException(status_code=403, detail=OWN_FRAME_ONLY)
    return auth_context

# Mirrors the registry/TEG BALANCE_MOVING_EVENT_TYPES (event_emitter.py:63-67); W4 phase 1: with the new names.
_BALANCE_MOVING = ledger_names.expand_live({
    "TokensIssued", "TokensTransferred", "TokensStaked", "TokensUnstaked",
    "BalanceCorrected", "DisputeSlash", "DisputeCompensationMinted",
    "TransactionFeeCollected", "RewardsAutoCompounded", "ProjectionSnapshot",
    "LedgerBalanceChanged",
})

_MAX_SEARCH_SPAN = timedelta(days=31)   # hard cap on the search window
_MAX_PARTIES = 100                      # the most accounts one search names (V0682 82-S3, F11)
_MAX_SCAN_SPAN = timedelta(days=7)      # detector scan is heavier per-row → tighter
_STMT_TIMEOUT_MS = 9000


def _ser(e: EventModel) -> Dict[str, Any]:
    return {
        "id": str(e.id),
        "event_type": e.event_type,
        "aggregate_id": e.aggregate_id,
        "aggregate_type": e.aggregate_type,
        "data": e.data,
        "metadata": e.event_metadata,
        "timestamp": e.timestamp.isoformat() if e.timestamp else None,
        "version": e.version,
        "source_service": e.source_service,
        "idempotency_key": e.idempotency_key,
        "seq": e.seq,
    }


def _parse_ts(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"bad timestamp: {s!r} (use ISO 8601)")


def _window(start: Optional[str], end: Optional[str], default_hours: int, max_span: timedelta):
    end_dt = _parse_ts(end) or datetime.now(timezone.utc)
    start_dt = _parse_ts(start) or (end_dt - timedelta(hours=default_hours))
    if start_dt >= end_dt:
        raise HTTPException(status_code=422, detail="start must be before end")
    if (end_dt - start_dt) > max_span:
        raise HTTPException(status_code=422, detail=f"window too wide (max {max_span.days}d)")
    return start_dt, end_dt


async def _arm_timeout(db: AsyncSession) -> None:
    # First statement in the request txn — caps any runaway query at the DB.
    await db.execute(text(f"SET LOCAL statement_timeout = {_STMT_TIMEOUT_MS}"))


@router.get("/search", summary="Time-windowed payload search (read-only)")
async def search(
    start: Optional[str] = Query(default=None, description="ISO 8601; default end-24h"),
    end: Optional[str] = Query(default=None, description="ISO 8601; default now"),
    event_type: Optional[str] = Query(default=None, description="single or comma-separated"),
    aggregate_id: Optional[str] = Query(default=None),
    transaction_id: Optional[str] = Query(default=None, description="data->>'transaction_id'"),
    kind: Optional[str] = Query(default=None, description="data->>'kind' (LedgerBalanceChanged)"),
    source_service: Optional[str] = Query(default=None),
    idempotency_prefix: Optional[str] = Query(default=None, description="idempotency_key LIKE prefix%"),
    # V0679 78-HS: data->>'ref', the movement's reference the TEG's outbox puts on LedgerBalanceChanged (77-S1: an fx/move leg's
    # own idempotency key), so a registry reads one leg's record by its key
    ref: Optional[str] = Query(default=None, max_length=160, description="data->>'ref' (LedgerBalanceChanged: the movement's key)"),
    # V0682 82-S3 (F11): the accounts an event concerns, as the registry's transaction export reads them (aggregate_id, data.from,
    # data.to, data.agent_did), so a registry reads one account's events in the ledger instead of every account's and filtering after
    parties: Optional[str] = Query(default=None, max_length=12000,
                                   description="comma-separated DIDs (at most 100): events whose aggregate, data.from, data.to or data.agent_did is one"),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    db: AsyncSession = Depends(get_db),
    auth: Dict = Security(require_own_frame),
):
    start_dt, end_dt = _window(start, end, 24, _MAX_SEARCH_SPAN)
    party_dids: List[str] = []
    if parties is not None:
        party_dids = list(dict.fromkeys(p.strip() for p in parties.split(",") if p.strip()))
        # a parties filter that names nothing would answer every account's events under an echo that says it filtered
        if not party_dids:
            raise HTTPException(status_code=422, detail="parties names no account")
        if len(party_dids) > _MAX_PARTIES:
            raise HTTPException(status_code=422, detail=f"parties names at most {_MAX_PARTIES} accounts")
    await _arm_timeout(db)

    stmt = select(EventModel).where(
        EventModel.timestamp >= start_dt, EventModel.timestamp <= end_dt
    )
    if event_type:
        types = [t.strip() for t in event_type.split(",") if t.strip()]
        stmt = stmt.where(EventModel.event_type.in_(types)) if len(types) > 1 else stmt.where(EventModel.event_type == types[0])
    if aggregate_id:
        stmt = stmt.where(EventModel.aggregate_id == aggregate_id)
    if transaction_id:
        stmt = stmt.where(EventModel.data["transaction_id"].astext == transaction_id)
    if kind:
        stmt = stmt.where(EventModel.data["kind"].astext == kind)
    if source_service:
        stmt = stmt.where(EventModel.source_service == source_service)
    if idempotency_prefix:
        stmt = stmt.where(EventModel.idempotency_key.like(f"{idempotency_prefix}%"))
    if ref:
        stmt = stmt.where(EventModel.data["ref"].astext == ref)
    if party_dids:
        stmt = stmt.where(or_(
            EventModel.aggregate_id.in_(party_dids),
            EventModel.data["from"].astext.in_(party_dids),
            EventModel.data["to"].astext.in_(party_dids),
            EventModel.data["agent_did"].astext.in_(party_dids),
        ))
    # V0682 82-S3 (F11): the event's id breaks a tie of timestamps, so the pages of one window partition it: ordered by the
    # timestamp alone, events sharing one could come back in another order on the next page's query, and a reader paging
    # with offset (the registry's audit read walks a window this way) would skip one and never know
    stmt = stmt.order_by(
        *((EventModel.timestamp.desc(), EventModel.id.desc()) if order == "desc" else (EventModel.timestamp.asc(), EventModel.id.asc()))
    ).limit(limit).offset(offset)

    rows = (await db.execute(stmt)).scalars().all()
    # V0679 78-HS: the filters this search applied, echoed: a reader that sent one an older store does not know is answered
    # unfiltered with a 200, and only the echo tells it so
    applied = {k: v for k, v in (("event_type", event_type), ("aggregate_id", aggregate_id), ("transaction_id", transaction_id),
                                 ("kind", kind), ("source_service", source_service), ("idempotency_prefix", idempotency_prefix),
                                 ("ref", ref), ("parties", parties)) if v}
    return {
        "events": [_ser(e) for e in rows],
        "count": len(rows),
        "truncated": len(rows) == limit,
        "window": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
        "applied_filters": applied,
    }


@router.get("/trace/{transaction_id}", summary="Full event timeline for one transaction_id")
async def trace(
    transaction_id: str,
    limit: int = Query(default=2000, ge=1, le=5000),
    db: AsyncSession = Depends(get_db),
    auth: Dict = Security(require_own_frame),
):
    """All events sharing data->>'transaction_id' (rides idx_events_data_txid),
    oldest-first — the cross-leg money path for a transfer/order/saga."""
    await _arm_timeout(db)
    # NO ORDER BY in SQL: a `ORDER BY timestamp` makes the planner scan idx_timestamp
    # and FILTER on data->>'transaction_id' (a near-full 88M-row scan → statement_timeout).
    # Drive the txid index (idx_events_data_txid), then sort the few legs in Python.
    stmt = (
        select(EventModel)
        .where(EventModel.data["transaction_id"].astext == transaction_id)
        .limit(limit)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    rows.sort(key=lambda e: e.timestamp or datetime(1970, 1, 1, tzinfo=timezone.utc))
    return {"transaction_id": transaction_id, "events": [_ser(e) for e in rows], "count": len(rows)}


async def _count_samples(db, base_where, start_dt, end_dt) -> Dict[str, Any]:
    cnt = (
        await db.execute(
            select(func.count()).select_from(EventModel).where(
                EventModel.timestamp >= start_dt, EventModel.timestamp <= end_dt, *base_where
            )
        )
    ).scalar_one()
    samples: List[str] = []
    if cnt:
        sids = (
            await db.execute(
                select(EventModel.id).where(
                    EventModel.timestamp >= start_dt, EventModel.timestamp <= end_dt, *base_where
                ).order_by(EventModel.timestamp.desc()).limit(5)
            )
        ).scalars().all()
        samples = [str(x) for x in sids]
    return {"count": int(cnt), "samples": samples}


@router.get("/scan", summary="Detector battery over a bounded window (read-only)")
async def scan(
    start: Optional[str] = Query(default=None),
    end: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    auth: Dict = Security(require_own_frame),
):
    """Bounded-window anomaly detectors. Every detector is a count+samples over
    the [start,end] window (default 24h, max 7d) — anchored on idx_timestamp."""
    start_dt, end_dt = _window(start, end, 24, _MAX_SCAN_SPAN)
    await _arm_timeout(db)
    findings: List[Dict[str, Any]] = []

    # D1 — balance-moving event with NULL idempotency_key (the ES write boundary
    # should 400 these; any present = a leak that breaks exactly-once dedup).
    d = await _count_samples(
        db, [EventModel.event_type.in_(_BALANCE_MOVING), EventModel.idempotency_key.is_(None)],
        start_dt, end_dt,
    )
    if d["count"]:
        findings.append({"key": "idem_null_balance_moving", "severity": "high",
                         "title": "Balance-moving events with NULL idempotency_key",
                         "detail": "These bypass exactly-once dedup — the append boundary should reject them.",
                         **d})

    # D2 — LedgerBalanceChanged with unknown/mixed kind (informational: transfers
    # are NORMALLY 'unknown' → this is a trend signal, not per-row alarm).
    d = await _count_samples(
        db, [EventModel.event_type == "LedgerBalanceChanged",
             EventModel.data["kind"].astext.in_(["unknown", "mixed"])],
        start_dt, end_dt,
    )
    findings.append({"key": "ledger_unknown_kind", "severity": "info",
                     "title": "LedgerBalanceChanged with unknown/mixed kind",
                     "detail": "Normal for transfers/fx/fee (→ transit_net, Δ-neutral). Watch for spikes vs baseline; a mis-stamped mint/burn here would be supply-invisible.",
                     **d})

    # D3 — SupplyInvariantBreach events in window (cosmetic read-skew is common;
    # sustained clusters are not).
    d = await _count_samples(db, [EventModel.event_type == "SupplyInvariantBreach"], start_dt, end_dt)
    if d["count"]:
        findings.append({"key": "supply_breach_events", "severity": "warn" if d["count"] < 20 else "high",
                         "title": "SupplyInvariantBreach events emitted",
                         "detail": "Transient ±1-2 under cross-frame load is cosmetic read-skew; a sustained cluster is a real breach.",
                         **d})

    # D4 — FX route/swap refunds + dead-letters (stranded-value risk class).
    d = await _count_samples(
        db, [EventModel.event_type.in_(["FxRouteRefunded", "FxRouteDeadLettered", "FxSwapRefunded"])],
        start_dt, end_dt,
    )
    if d["count"]:
        findings.append({"key": "fx_refund_deadletter", "severity": "info",
                         "title": "FX route/swap refunds + dead-letters",
                         "detail": "Post-conversion dead-letters can strand value at the dest @fx_router (Δ-neutral, invisible to supply audit). Drill to confirm origins were made whole.",
                         **d})

    # D5 — cross-frame refunds (high volume = saga churn; pair-check needs both frames).
    d = await _count_samples(db, [EventModel.event_type == "CrossFrameTransferRefunded"], start_dt, end_dt)
    if d["count"]:
        findings.append({"key": "cross_frame_refunded", "severity": "info",
                         "title": "Cross-frame transfers refunded",
                         "detail": "Each must have a matching receiver-side reverse; a refund without reverse over-credits the receiver. Confirm cross-frame.",
                         **d})

    # Context: top event types in window (not a finding — orientation).
    top = (
        await db.execute(
            select(EventModel.event_type, func.count().label("n")).where(
                EventModel.timestamp >= start_dt, EventModel.timestamp <= end_dt
            ).group_by(EventModel.event_type).order_by(text("n DESC")).limit(15)
        )
    ).all()

    return {
        "window": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
        "findings": findings,
        "event_type_histogram": [{"event_type": t, "count": int(n)} for (t, n) in top],
    }


# ── V0683 83-TR: the edges a money walk reads ──────────────────────────────────────────────────────────────────────────
# The registry's outflow walk (services/forensic_outflow) follows money from one transaction onward; this frame's TEG is
# its source of truth, and this store says what the ledger holds beside it: whether a payment's event is here (or only
# here), which swap, route or cross-frame transfer a payment belongs to, and the other side of a cross-frame move. One
# POST answers a batch; every party is read in its own savepoint (a party whose read times out is named with its error
# and the others still answer), every list has a cap and says when it reached it, and the request is echoed back.
#   senders    the events an account caused (aggregate_id), of the types that move money or cross a frame
#   receivers  the events paying an account (data.to), of the same types
#   ids        the events carrying one of the named transaction, transfer, swap or route ids (each on its own index)

EDGE_TYPES = sorted(ledger_names.expand_live({
    "TokensTransferred", "TransactionFeeCollected", "CrossRegistryTransferCompleted",
    "CrossFrameTransferInitiated", "CrossFrameTransferSettled", "CrossFrameTransferRefunded", "CrossFrameTransferReversed",
    "FxSwapSettled", "FxSwapRefunded", "FxRouteSettled", "FxRouteRefunded", "FxRouteStranded", "FxRouteDeadLettered",
}))
EDGE_ID_FIELDS = ("transaction_id", "transfer_id", "swap_id", "route_id")
_MAX_EDGE_PARTIES = 50
_MAX_EDGE_IDS = 100            # per id field
_MAX_EDGE_ID_ROWS = 1000       # all id lookups together


class EdgeParty(BaseModel):
    did: str = Field(..., min_length=3, max_length=255)
    since: str
    until: str


class EdgesRequest(BaseModel):
    senders: List[EdgeParty] = Field(default_factory=list, max_length=_MAX_EDGE_PARTIES)
    receivers: List[EdgeParty] = Field(default_factory=list, max_length=_MAX_EDGE_PARTIES)
    ids: Dict[str, List[str]] = Field(default_factory=dict)
    limit: int = Field(default=200, ge=1, le=500, description="events per party")


async def _party_read(db: AsyncSession, stmt, limit: int) -> Dict[str, Any]:
    try:
        async with db.begin_nested():
            rows = list((await db.execute(stmt.limit(limit + 1))).scalars().all())
    except Exception as e:  # noqa: BLE001
        first = (str(e).splitlines() or [""])[0][:200]
        logger.warning("[forensics] an edges read did not finish: %s: %s", type(e).__name__, first)
        return {"error": "timeout" if "statement timeout" in str(e) else type(e).__name__}
    return {"events": [_ser(e) for e in rows[:limit]], "truncated": len(rows) > limit}


@router.post("/edges", summary="The money edges of named accounts and ids (read-only, batched)")
async def edges(
    req: EdgesRequest = Body(...),
    db: AsyncSession = Depends(get_db),
    auth: Dict = Security(require_own_frame),
):
    unknown = sorted(set(req.ids) - set(EDGE_ID_FIELDS))
    if unknown:
        raise HTTPException(status_code=422, detail=f"ids names an unknown field: {', '.join(unknown)}")
    ids = {f: list(dict.fromkeys(str(v) for v in (req.ids.get(f) or []) if str(v).strip())) for f in EDGE_ID_FIELDS}
    for f, vals in ids.items():
        if len(vals) > _MAX_EDGE_IDS:
            raise HTTPException(status_code=422, detail=f"ids.{f} names at most {_MAX_EDGE_IDS} ids")
        if any(len(v) > 160 for v in vals):
            raise HTTPException(status_code=422, detail=f"an id in ids.{f} is longer than 160 characters")
    if not (req.senders or req.receivers or any(ids.values())):
        raise HTTPException(status_code=422, detail="name at least one sender, receiver or id")
    windows = [(p, *_window(p.since, p.until, 24, _MAX_SEARCH_SPAN)) for p in (*req.senders, *req.receivers)]
    await _arm_timeout(db)

    out: Dict[str, Any] = {"senders": [], "receivers": [], "ids": {}}
    for i, (p, start_dt, end_dt) in enumerate(windows):
        side = "senders" if i < len(req.senders) else "receivers"
        party = EventModel.aggregate_id == p.did if side == "senders" else EventModel.data["to"].astext == p.did
        stmt = (select(EventModel)
                .where(party, EventModel.event_type.in_(EDGE_TYPES),
                       EventModel.timestamp >= start_dt, EventModel.timestamp <= end_dt)
                .order_by(EventModel.timestamp.asc(), EventModel.id.asc()))
        out[side].append({"did": p.did, "since": start_dt.isoformat(), "until": end_dt.isoformat(),
                          **(await _party_read(db, stmt, req.limit))})

    budget = _MAX_EDGE_ID_ROWS
    for f in EDGE_ID_FIELDS:
        if not ids[f]:
            continue
        field = EventModel.data[f].astext
        # the IS NOT NULL clause is the partial index's own predicate, so the planner can prove the index applies
        stmt = select(EventModel).where(field.isnot(None), field.in_(ids[f]))
        got = await _party_read(db, stmt, budget)
        if "error" in got:
            out["ids"][f] = {"error": got["error"]}
            continue
        by: Dict[str, List[Dict[str, Any]]] = {v: [] for v in ids[f]}
        for ev in got["events"]:
            by.setdefault(str((ev.get("data") or {}).get(f)), []).append(ev)
        for evs in by.values():
            evs.sort(key=lambda e: (e.get("timestamp") or "", e.get("id") or ""))
        budget = max(1, budget - len(got["events"]))
        out["ids"][f] = {"events": by, "truncated": got["truncated"]}

    out["applied"] = {"senders": len(req.senders), "receivers": len(req.receivers),
                      "ids": {f: len(v) for f, v in ids.items() if v}, "limit": req.limit, "event_types": EDGE_TYPES}
    out["read_at"] = datetime.now(timezone.utc).isoformat()
    return out

