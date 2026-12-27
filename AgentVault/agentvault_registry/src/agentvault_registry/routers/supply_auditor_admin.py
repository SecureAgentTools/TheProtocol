"""Admin API for the supply_auditor worker (§pass28 Phase 4).

Endpoints under `/api/v1/admin/supply-auditor/*`, all admin_platform-gated.
The worker runs on EVERY registry (both Frame A registry-a and Frame B
frame-b-registry by default — no env gate). The status endpoint aggregates
fleet-wide via Prometheus `registry_id` label.

  GET /admin/supply-auditor/status   — fleet snapshot: 24h cycles + breaches
                                       per registry, latest audit values
                                       per frame, live delta
  GET /admin/supply-auditor/events   — paginated EventStore feed for
                                       SupplyInvariantBreach (the worker's
                                       only emit; rare in healthy steady state)
  GET /admin/supply-auditor/seam     — the independent auditor's newest seam
                                       verdicts for the pairs this registry is
                                       in (V0677 77-S5, the FX Desk's line)

Note: this is the *worker's* admin surface. The EventStore's own
`/projections/supply-audit` endpoint remains the authoritative read for
the current invariant state — this admin endpoint wraps it with worker-cycle
context (when last polled, fail count, breach history).
"""
from __future__ import annotations

import asyncio
import datetime
import logging
import os
from agentvault_registry.core.observability_urls import prometheus_url
import time
from typing import Any, Dict, List, Optional

import httpx
from agentvault_registry.core.prom_self import sel  # this registry's own series in the shared Prometheus
from fastapi import APIRouter, Depends, HTTPException, Query, Security

from .. import models, security
from ..core import unread
from ..background_tasks.supply_auditor import get_last_cycle_stats
from ..es_ssl_helper import get_httpx_verify

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/supply-auditor", tags=["Admin — Supply Auditor"])

PROMETHEUS_URL = prometheus_url()   # §FRAMEKIT P3.1: one reader (core/observability_urls.py)
EVENT_STORE_URL = os.environ.get("EVENT_STORE_URL", "http://event-store:8200")
EVENT_STORE_INTERNAL_KEY = (
    os.environ.get("EVENT_STORE_API_KEY")
    or os.environ.get("EVENT_STORE_INTERNAL_KEY")
    or ""
)

_STATUS_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_STATUS_CACHE_TTL_SEC = 5.0


# ---------------------------------------------------------------------------
# Prometheus helpers
# ---------------------------------------------------------------------------

async def _prom_instant(client: httpx.AsyncClient, query: str) -> Optional[List[Dict[str, Any]]]:
    return await unread.prom_instant(client, PROMETHEUS_URL, query)


def _sum_by(result: List[Dict[str, Any]], label: str) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for s in result:
        labels = s.get("metric", {})
        v = s.get("value")
        try:
            val = float(v[1])
        except (TypeError, ValueError, IndexError):
            continue
        key = labels.get(label) or "_"
        out[key] = out.get(key, 0.0) + val
    return out


def _max_by(result: List[Dict[str, Any]], label: str) -> Dict[str, float]:
    """For gauges with `multiprocess_mode='max'` we want last value per registry."""
    out: Dict[str, float] = {}
    for s in result:
        labels = s.get("metric", {})
        v = s.get("value")
        try:
            val = float(v[1])
        except (TypeError, ValueError, IndexError):
            continue
        key = labels.get(label) or "_"
        if key not in out or val > out[key]:
            out[key] = val
    return out


def _sum_value(result: List[Dict[str, Any]]) -> float:
    out = 0.0
    for s in result:
        v = s.get("value")
        try:
            out += float(v[1])
        except (TypeError, ValueError, IndexError):
            pass
    return out


# ---------------------------------------------------------------------------
# EventStore helpers
# ---------------------------------------------------------------------------

async def _fetch_supply_audit_live(client: httpx.AsyncClient) -> Optional[Dict[str, Any]]:
    """Read the EventStore's own /projections/supply-audit endpoint.

    This is the authoritative current-state view. The worker just polls it.
    We surface it here so the modal can show both Frame A and Frame B values
    side-by-side; the worker's recorded snapshot might be one cycle behind.
    """
    headers = {"X-Internal-Key": EVENT_STORE_INTERNAL_KEY} if EVENT_STORE_INTERNAL_KEY else {}
    try:
        r = await client.get(
            f"{EVENT_STORE_URL}/api/v1/projections/supply-audit",
            headers=headers,
            timeout=4.0,
        )
        if r.status_code != 200:
            return None
        return r.json()
    except Exception as e:
        logger.debug(f"[SupplyAuditorAdmin] EventStore audit fetch failed: {e}")
        return None


async def _fetch_cross_frame_audit_live(client: httpx.AsyncClient) -> Optional[Dict[str, Any]]:
    """Read the EventStore's /projections/cross-frame-audit.

    SF-4 cross-frame supply consistency + the FX invariants I1 (per-frame Δ=0),
    I2 (fx_reserve solvency ≥ floor) and I3 (per-swap value conservation, WS-E).
    This is an EventStore-only projection; the registry has no generic ES-path
    proxy, so this read-only mirror powers the FX Desk integrity panel (B8).
    """
    headers = {"X-Internal-Key": EVENT_STORE_INTERNAL_KEY} if EVENT_STORE_INTERNAL_KEY else {}
    try:
        r = await client.get(
            f"{EVENT_STORE_URL}/api/v1/projections/cross-frame-audit",
            headers=headers,
            timeout=6.0,
        )
        if r.status_code != 200:
            return None
        return r.json()
    except Exception as e:
        logger.debug(f"[SupplyAuditorAdmin] EventStore cross-frame-audit fetch failed: {e}")
        return None


async def _es_fetch_breaches(client: httpx.AsyncClient, limit: int) -> Optional[List[Dict[str, Any]]]:
    headers = {"X-Internal-Key": EVENT_STORE_INTERNAL_KEY} if EVENT_STORE_INTERNAL_KEY else {}
    return await unread.event_list(client, f"{EVENT_STORE_URL}/api/v1/events/",
                                   params={"event_type": "SupplyInvariantBreach", "limit": limit},
                                   headers=headers, timeout=4.0)


def _flatten_breach(raw: Dict[str, Any]) -> Dict[str, Any]:
    data = raw.get("data") or {}
    return {
        "event_id": raw.get("id") or raw.get("event_id"),
        "timestamp": raw.get("timestamp") or raw.get("created_at"),
        "delta": data.get("delta"),
        "net_supply": data.get("net_supply"),
        "total_circulating": data.get("total_circulating"),
        "tokens_issued": data.get("tokens_issued"),
        "tokens_destroyed": data.get("tokens_destroyed"),
        "tokens_fees": data.get("tokens_fees"),
        "tolerance": data.get("tolerance"),
        "auto_lockdown": data.get("auto_lockdown"),
        "audit_type": data.get("audit_type"),
        "detected_at": data.get("detected_at"),
    }


# ---------------------------------------------------------------------------
# Status builder
# ---------------------------------------------------------------------------

async def _build_status() -> Dict[str, Any]:
    cycles_24h_q   = f'sum by (registry_id) (increase({sel("supply_audit_cycle_total")}[24h]))'
    breaches_24h_q = f'sum by (registry_id) (increase({sel("supply_audit_breaches_total")}[24h]))'
    errors_24h_q   = f'sum by (registry_id, reason) (increase({sel("supply_audit_errors_total")}[24h]))'
    last_delta_q   = f'{sel("supply_audit_last_delta")}'
    net_supply_q   = f'{sel("supply_audit_net_supply")}'
    circulating_q  = f'{sel("supply_audit_circulating")}'

    # §SOVKIT T5 (2026-09-14): one client serves Prometheus and the live store audit; the store's TLS context serves both
    async with httpx.AsyncClient(timeout=5.0, verify=get_httpx_verify()) as client:
        cycles, breaches, errs, last_delta, net_supply, circulating, live = await asyncio.gather(
            _prom_instant(client, cycles_24h_q),
            _prom_instant(client, breaches_24h_q),
            _prom_instant(client, errors_24h_q),
            _prom_instant(client, last_delta_q),
            _prom_instant(client, net_supply_q),
            _prom_instant(client, circulating_q),
            _fetch_supply_audit_live(client),
        )

    # None: that query was not answered, and everything counted from it is null. A delta that was not read is never 0
    cycles_by_registry  = unread.when_read(cycles, _sum_by, "registry_id")
    breach_by_registry  = unread.when_read(breaches, _sum_by, "registry_id")
    delta_by_registry   = unread.when_read(last_delta, _max_by, "registry_id")
    supply_by_registry  = unread.when_read(net_supply, _max_by, "registry_id")
    circ_by_registry    = unread.when_read(circulating, _max_by, "registry_id")

    # Group errors_by_registry (sum across reasons).
    errors_by_registry: Optional[Dict[str, float]] = None
    errors_by_reason: Optional[Dict[str, float]] = None
    if errs is not None:
        errors_by_registry, errors_by_reason = {}, {}
        for s in errs:
            labels = s.get("metric", {})
            v = s.get("value")
            try:
                val = float(v[1])
            except (TypeError, ValueError, IndexError):
                continue
            rid = labels.get("registry_id") or "_"
            rsn = labels.get("reason") or "_"
            errors_by_registry[rid] = errors_by_registry.get(rid, 0.0) + val
            errors_by_reason[rsn] = errors_by_reason.get(rsn, 0.0) + val

    rollups = (cycles_by_registry, breach_by_registry, errors_by_registry,
               delta_by_registry, supply_by_registry, circ_by_registry)
    registries = unread.keys_of(*rollups)

    per_registry: Optional[List[Dict[str, Any]]] = None
    if registries is not None:
        per_registry = []
        for rid in sorted(r for r in registries if r and r != "_"):
            breached = unread.total(breach_by_registry, lambda k: k == rid)
            delta = (delta_by_registry or {}).get(rid)
            # healthy takes both reads: without a delta, or without the breach count, there is no verdict
            per_registry.append({
                "registry_id": rid,
                "cycles_24h": unread.total(cycles_by_registry, lambda k: k == rid),
                "breaches_24h": breached,
                "errors_24h": unread.total(errors_by_registry, lambda k: k == rid),
                "last_delta": delta,
                "net_supply": (supply_by_registry or {}).get(rid),
                "total_circulating": (circ_by_registry or {}).get(rid),
                "healthy": None if delta is None or breached is None else breached == 0 and delta == 0,
            })

    # This registry's own recorded cycle. Before the first audit succeeds its figures are placeholders, not readings
    local = get_last_cycle_stats()
    if not local.get("last_audit_iso"):
        for key in ("delta", "net_supply", "total_circulating", "tokens_issued", "tokens_destroyed", "tokens_fees"):
            local[key] = None

    return unread.named({
        "summary": {
            "cycles_24h": unread.total(cycles_by_registry),
            "breaches_24h": unread.total(breach_by_registry),
            "errors_24h": unread.total(errors_by_registry),
            "registries_reporting": None if any(r is None for r in rollups) else len(per_registry),
            # Live ground-truth from EventStore /supply-audit (may be None if ES unreachable):
            "live_status": (live or {}).get("status"),
            "live_delta": (live or {}).get("delta"),
            "live_net_supply": (live or {}).get("net_supply"),
            "live_total_circulating": (live or {}).get("total_circulating"),
        },
        "errors_by_reason": None if errors_by_reason is None else {k: int(v) for k, v in errors_by_reason.items()},
        "per_registry": per_registry,
        "live_audit": live,                          # Full EventStore payload for the modal Live tab
        "local_last_cycle": local,                   # This registry's most-recent recorded cycle
        "snapshot_iso": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }, prometheus=[cycles, breaches, errs, last_delta, net_supply, circulating], event_store=[live])


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/status")
async def status_endpoint(
    _admin: models.Developer = Security(security.require_admin_flag("admin_platform")),
):
    """Supply auditor fleet snapshot — 5s cached."""
    now = time.monotonic()
    cached = _STATUS_CACHE.get("data")
    if cached is not None and (now - _STATUS_CACHE.get("ts", 0.0)) < _STATUS_CACHE_TTL_SEC:
        return cached
    data = await _build_status()
    _STATUS_CACHE["data"] = data
    _STATUS_CACHE["ts"] = now
    return data


@router.get("/events")
async def events_endpoint(
    limit: int = Query(50, ge=1, le=200),
    _admin: models.Developer = Security(security.require_admin_flag("admin_platform")),
):
    """SupplyInvariantBreach event feed (rare in healthy steady state)."""
    async with httpx.AsyncClient(timeout=6.0, verify=get_httpx_verify()) as client:  # §SOVKIT T5: the store's TLS context
        raw = await _es_fetch_breaches(client, limit)
    events = unread.when_read(raw, lambda rows: sorted((_flatten_breach(r) for r in rows),
                                                       key=lambda e: e.get("timestamp") or "", reverse=True))
    return unread.named({
        "events": None if events is None else events[:limit],
        "total_returned": None if events is None else min(len(events), limit),
        "filters_applied": {"limit": limit},
    }, event_store=[raw])


@router.get("/cross-frame-audit")
async def cross_frame_audit_endpoint(
    _admin: models.Developer = Security(security.require_admin_flag("admin_platform")),
):
    """FX Desk integrity (B8): read-only proxy to the EventStore's
    /projections/cross-frame-audit. Surfaces the FX invariants (I1 per-frame Δ=0,
    I2 reserve solvency, I3 per-swap value-conservation) + per-frame replication
    so the FX Desk can render live cross-frame supply/value integrity instead of a
    "pending" placeholder. Returns {available: false, ...} when this frame's ES has
    no such projection (e.g. a non-FX frame) so the UI degrades gracefully.
    """
    # The EventStore is reached over mTLS (https nginx-event-store sidecar) on
    # sandbox/prod — a plain client fails (HTTP 000). get_httpx_verify() returns
    # an SSLContext carrying the SPIRE bundle CA + our client SVID (full mTLS),
    # or True for a plain-http ES. Mirrors event_emitter / es_ssl_helper.
    async with httpx.AsyncClient(timeout=8.0, verify=get_httpx_verify()) as client:
        data = await _fetch_cross_frame_audit_live(client)
    if data is None:
        return {"available": False, "reason": "EventStore cross-frame-audit unavailable on this frame."}
    if isinstance(data, dict):
        return {"available": True, **data}
    return {"available": True, "data": data}


# ---------------------------------------------------------------------------
# V0677 77-S5: the seam between two frames, for the FX Desk's line
# ---------------------------------------------------------------------------

def seam_rows_for(trust_domain: str, answer: Any) -> Optional[Dict[str, Any]]:
    """The auditor's /api/auditor/seam answer cut to the pairs `trust_domain` is in, each row passed through untouched (a
    signed row: its payload text, digest, signature and kid; re-shaping it would leave a row nobody can verify). None when
    the answer is not the seam route's (an auditor before V0677 answers the path with its page)."""
    if not isinstance(answer, dict) or not isinstance(answer.get("pairs"), list) or not isinstance(answer.get("mode"), str):
        return None
    td = (trust_domain or "").strip().lower()
    rows = [r for r in answer["pairs"] if isinstance(r, dict) and td and td in str(r.get("pair") or "").lower().split("~")]
    return {"mode": answer["mode"], "standard": answer.get("standard"), "kid": answer.get("kid"), "pairs": rows}


@router.get("/seam")
async def seam_endpoint(
    _admin: models.Developer = Security(security.require_admin_flag("admin_platform")),
):
    """The independent auditor's newest seam verdicts (TPSA-SEAM-1.0) for the pairs this registry is in: the FX Desk's
    line (V0677 77-S5). Read server-side from AUDITOR_PUBLIC_URL (services/federation_ballot.auditor_url), as
    admin_command's auditor-latest does: the auditor serves no CORS headers. Read-only, admin-gated like the B8 read.

    available false, with the reason: the auditor answered without the seam route. A 502: the auditor could not be read
    (unreachable, a 5xx, a timeout), so the desk says its read failed and never that this frame has no verdict."""
    from ..services.federation_ballot import auditor_url, own_identity
    base = auditor_url()
    td = own_identity()["trust_domain"]
    try:
        async with httpx.AsyncClient(timeout=6.0, verify=True) as client:   # the public auditor host: the system roots
            r = await client.get(f"{base}/api/auditor/seam")
    except Exception as e:  # noqa: BLE001 - an unreachable auditor is a failed read, said as one
        raise HTTPException(status_code=502, detail=f"the auditor could not be read: {type(e).__name__}")
    if r.status_code >= 500:
        raise HTTPException(status_code=502, detail=f"the auditor answered {r.status_code}")
    try:
        answer = r.json() if r.status_code == 200 else None
    except ValueError:
        answer = None
    view = seam_rows_for(td, answer)
    if view is None:
        return {"available": False, "auditor": base, "trust_domain": td,
                "reason": "the auditor publishes no seam verdicts (an auditor before V0677)"}
    return {"available": True, "auditor": base, "trust_domain": td, **view}
