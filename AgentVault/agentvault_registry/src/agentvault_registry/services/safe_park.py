"""V0683 83-PH: safe-park, an advisory request beside the freeze (migration 0311).

Nothing here is a safety function. A suspension stops money and new authority at once; toward a machine the registry
can only ASK its proxy to ask the machine's own controller to come to rest, and the controller may decline. The emergency
stop, the safety-rated stops and the safety controller stay the machine's.

- An owner chooses per agent: freeze only (the default: no row, or `park` false) or freeze and a park request
  (`set_choice`).
- With the park request on, park is REQUIRED while the agent is suspended (any source) or revoked, and after a permit
  naming the machine (a permit with physical caveats, services/physical_caveats) was revoked, until the machine reports
  parked once (`note_permits_revoked`, `note_report`).
- `state` is the agent's current state as the proxy reads it: the answer to its status report, the answer to a signed
  anchor (services/evidence_anchors). It names the status and the park reasons {class, since}; the proxy works from the
  newest reading, never from one old event. A suspended or revoked agent gets no status answer (admission refuses its
  report); it learns its state from the refusal's type (errors/agent_suspended, errors/agent_revoked) or a signed anchor.
- `agent.safe_park_requested` goes out through the signed webhook channel as the faster path where a site allows an
  inbound port; the state stays the truth.
- Only where MACHINE_PROXY_MODE is on (core/machine_proxy_mode; off unless set): off, the choice reads as freeze only
  for every agent, so no park request is opened or announced, and no report clears one.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

REASON_SUSPENDED = "suspended"
REASON_REVOKED = "revoked"
REASON_PERMIT_REVOKED = "permit_revoked"
# what a proxy may report about its machine, and about the last park request it sent
MACHINE_STATES = ("idle", "working", "park_requested", "parked", "offline")
PARK_OUTCOMES = ("requested", "acknowledged", "declined", "unreachable", "parked")


def deadline_s() -> int:
    """SAFE_PARK_DEADLINE_S (default 300): the time a site is asked to come to rest in, named in the webhook. Information
    for the site's controller; nothing here acts on it."""
    try:
        return max(10, min(86400, int(os.getenv("SAFE_PARK_DEADLINE_S", "300"))))
    except ValueError:
        return 300


def _stamp(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, str):
        v = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    if v.tzinfo is None:
        v = v.replace(tzinfo=dt.timezone.utc)
    return v.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def choice(db: Any, did: str) -> bool:
    """True when the owner asked for a park request beside the freeze (never while MACHINE_PROXY_MODE is off)."""
    from ..core.machine_proxy_mode import machine_proxy_on
    if not machine_proxy_on():
        return False
    row = (await db.execute(text("SELECT park FROM agent_safe_park WHERE agent_did = :d"), {"d": did})).scalar()
    return row is True


async def set_choice(db: Any, did: str, park: bool, developer_id: Optional[int]) -> None:
    await db.execute(text(
        "INSERT INTO agent_safe_park (agent_did, park, updated_at, updated_by) VALUES (:d, :p, now(), :by) "
        "ON CONFLICT (agent_did) DO UPDATE SET park = excluded.park, updated_at = excluded.updated_at, "
        "updated_by = excluded.updated_by"), {"d": did, "p": bool(park), "by": developer_id})


async def open_requests(db: Any, did: str) -> List[Dict[str, Any]]:
    rows = (await db.execute(text(
        "SELECT reason, since FROM agent_park_requests WHERE agent_did = :d AND cleared_at IS NULL ORDER BY since"),
        {"d": did})).mappings().all()
    return [dict(r) for r in rows]


async def state(db: Any, agent: Any) -> Dict[str, Any]:
    """The agent's state as its proxy reads it: {status, park: {required, reasons: [{class, since}]}, safe_park}. With
    the owner's choice off, park is never required (freeze only), and the answer says so."""
    status = str(getattr(agent, "status", "") or "")
    on = await choice(db, agent.did)
    reasons: List[Dict[str, Any]] = []
    if on:
        if status == "suspended":
            reasons.append({"class": REASON_SUSPENDED, "since": _stamp(getattr(agent, "suspended_at", None))})
        elif status == "revoked":
            reasons.append({"class": REASON_REVOKED, "since": None})
        for r in await open_requests(db, agent.did):
            reasons.append({"class": r["reason"], "since": _stamp(r["since"])})
    return {"status": status, "safe_park": "freeze_and_park" if on else "freeze_only",
            "park": {"required": bool(reasons), "reasons": reasons}}


async def announce(did: str, reason: str, at: Optional[dt.datetime] = None) -> None:
    """The faster path: agent.safe_park_requested through the signed webhook channel (best effort; the state answer is
    the truth and the proxy reads it at its next report or signed anchor)."""
    try:
        from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
        await dispatch_webhook_for_agents(
            "agent.safe_park_requested",
            {"agent_did": did, "reason": reason, "requested_at": _stamp(at or dt.datetime.now(dt.timezone.utc)),
             "park_deadline_s": deadline_s()},
            [did], source_label="safe_park")
    except Exception:  # noqa: BLE001  the webhook is the faster path only
        logger.warning("[SAFE-PARK] the webhook for %s could not be sent: the state answer still carries it", did)


async def note_permits_revoked(db: Any, revoked: Iterable[Dict[str, Any]]) -> List[str]:
    """After permits were revoked: each machine named by a revoked permit with physical caveats, whose owner asked for a
    park request, gets one (open until it reports parked once). Returns the machines asked. The caller commits."""
    from agentvault_registry.services import physical_caveats
    asked: List[str] = []
    for row in revoked:
        holder = row.get("holder_agent_did")
        caveats = row.get("caveats") or {}
        if isinstance(caveats, str):
            import json
            caveats = json.loads(caveats)
        if not holder or not physical_caveats.names_a_machine(caveats):
            continue
        if not await choice(db, holder):
            continue
        await db.execute(text(
            "INSERT INTO agent_park_requests (agent_did, reason, token_id, since) VALUES (:d, :r, :t, now())"),
            {"d": holder, "r": REASON_PERMIT_REVOKED, "t": row.get("id")})
        asked.append(holder)
    return asked


async def note_report(db: Any, did: str, park: Optional[Dict[str, Any]], machine: Optional[Dict[str, Any]]) -> int:
    """A machine that reports parked (the outcome of its last park request, or its state word) answers the open park
    requests made before that reading (by the proxy's clock): they are cleared. Returns how many. The caller commits.
    Nothing while MACHINE_PROXY_MODE is off."""
    from ..core.machine_proxy_mode import machine_proxy_on
    if not machine_proxy_on():
        return 0
    at = None
    if park and park.get("outcome") == "parked":
        at = park.get("at")
    if machine and machine.get("state") == "parked":
        at = max(at, machine.get("read_at")) if at else machine.get("read_at")
    if not at:
        return 0
    res = await db.execute(text(
        "UPDATE agent_park_requests SET cleared_at = now(), cleared_how = 'reported_parked' "
        "WHERE agent_did = :d AND cleared_at IS NULL AND since <= :at"),
        {"d": did, "at": dt.datetime.fromisoformat(str(at).replace("Z", "+00:00"))})
    return int(getattr(res, "rowcount", 0) or 0)
