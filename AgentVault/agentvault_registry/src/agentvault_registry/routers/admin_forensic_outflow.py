"""V0683 83-TR: the outflow walk and the made-whole verdict, for this frame's admins.

POST /api/v1/admin/forensics/outflow     follow money from one transaction (or a continuation from another frame)
POST /api/v1/admin/forensics/made-whole  was the first transaction fully returned (this frame's side, or the verdict); a
                                         route's side reads the legs other sides found (found_ids) and names its own

Read-only for money: nothing here moves a unit. Each call carries a typed reason, and its record (who asked, about what,
why) is committed before anything is read; when that record cannot be written, nothing is answered (503).
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Security
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models, security
from ..database import get_db
from ..services import forensic_outflow as fo
from ..services import forensic_verdict as fv
from ..core import federation_view as fview
from ..services.forensic_readers import FrameReaders, own_frame

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/forensics")

Kind = Literal["transaction_id", "transfer_id", "swap_id", "route_id"]
MAX_PEER_SIDES = 4


def _reason(v: str) -> str:
    v = (v or "").strip()
    if len(v) < 8:
        raise ValueError("a reason of at least 8 characters is required: it is recorded with the query")
    return v


class OutflowRequest(BaseModel):
    reason: str = Field(..., max_length=500, description="Why this walk is run; recorded before anything is read.")
    anchor: Optional[str] = Field(None, max_length=160, description="The id the walk starts from.")
    kind: Kind = "transaction_id"
    hops: int = Field(fo.DEFAULT_HOPS, ge=1, le=fo.MAX_HOPS)
    horizon_days: int = Field(fo.DEFAULT_HORIZON_DAYS, ge=1, le=fo.MAX_HORIZON_DAYS)
    min_amount: Optional[Decimal] = Field(None, ge=0, description="Payments below this are summed, not followed.")
    carry: Optional[Dict[str, Any]] = Field(None, description="A continuation another frame's walk handed over.")

    _r = field_validator("reason")(_reason)


class MadeWholeRequest(BaseModel):
    reason: str = Field(..., max_length=500)
    anchor: str = Field(..., min_length=1, max_length=160)
    kind: Kind = "transaction_id"
    side_only: bool = Field(False, description="Answer only this frame's side (for a console combining frames).")
    peer_sides: List[Dict[str, Any]] = Field(default_factory=list, max_length=MAX_PEER_SIDES,
                                             description="Sides another frame's registry answered; labelled peer-asserted.")
    found_ids: List[str] = Field(default_factory=list, max_length=fv.FOUND_IDS_MAX,
                                 description="A route's legs another side found (its `found`), read here by exact id.")

    _r = field_validator("reason")(_reason)

    @field_validator("found_ids")
    @classmethod
    def _found_ids(cls, v: List[str]) -> List[str]:
        for x in v:
            if not isinstance(x, str) or not 1 <= len(x) <= fv.FOUND_ID_MAX_LEN or x != x.strip() or any(c.isspace() for c in x):
                raise ValueError(f"a found id is 1 to {fv.FOUND_ID_MAX_LEN} characters, without spaces")
        return list(dict.fromkeys(v))


def own_registry_key() -> str:
    """This registry's own key, the one the console and every peer derive for it (core/federation_view)."""
    try:
        return str(fview.self_entry().get("key") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _peer_sides(sides: List[Dict[str, Any]], local_frame: str, local_key: str) -> List[Dict[str, Any]]:
    """One side per registry: a side is named by its registry key where it carries one, else by its frame. A list that
    names one registry twice (this one included), or a frame twice where a side carries no key, is refused (422)."""
    named = [(local_key or None, local_frame or None)]
    out = []
    for s in sides:
        if not isinstance(s, dict):
            raise HTTPException(status_code=422, detail="a peer side is not an object")
        k = str(s.get("registry_key") or "").strip() or None
        f = str(s.get("frame") or "").strip() or None
        if not k and not f:
            raise HTTPException(status_code=422, detail="a peer side names no registry and no frame")
        for k2, f2 in named:
            if k and k2 and k == k2:
                raise HTTPException(status_code=422, detail=f"two sides for one registry ({k[:120]})")
            if (not k or not k2) and f and f == f2:
                raise HTTPException(status_code=422, detail=f"two sides for one frame ({f[:120]})")
        named.append((k, f))
        out.append({**s, "frame": f or k, "registry_key": k})
    return out


async def _record(db: AsyncSession, request: Request, admin: Any, action: str, target: str, details: Dict[str, Any]) -> str:
    """The query's record, committed before the read. Raises 503 when it cannot be written."""
    from ..security_oauth.audit_logger import SecurityAuditLog, SecurityEventType, clip_to_columns
    values = {"event_type": SecurityEventType.SUSPICIOUS_ACTIVITY, "action": f"admin.forensics.{action}",
              "outcome": "success", "severity": "info", "actor_type": "admin", "actor_id": str(getattr(admin, "id", "")),
              "actor_ip": getattr(getattr(request, "client", None), "host", None), "target_type": "forensic_anchor",
              "target_id": target, "user_agent": request.headers.get("user-agent")}
    clipped = clip_to_columns(values)
    if clipped:
        details = {**details, "clipped": clipped}
    try:
        rid = str(uuid.uuid4())
        db.add(SecurityAuditLog(id=rid, details=json.dumps(details, default=str), **values))
        await db.commit()
        return rid
    except Exception as e:  # noqa: BLE001
        logger.error("forensic query record failed (%s): nothing answered", type(e).__name__)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise HTTPException(status_code=503, detail="the query could not be recorded, so it was not run")


@router.post("/outflow", summary="Follow money from one transaction onward (admin, read-only)")
async def forensic_outflow(
    body: OutflowRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: models.Developer = Security(security.require_admin_flag("admin_platform")),
) -> Dict[str, Any]:
    if not body.anchor and not body.carry:
        raise HTTPException(status_code=422, detail="name an anchor (and its kind), or a carry from another frame")
    if body.carry is not None and (body.carry.get("path") not in ("2pc", "fx", "saga") or not body.carry.get("id")):
        raise HTTPException(status_code=422, detail="a carry names its path (2pc, fx or saga) and its id")
    target = str(body.anchor or body.carry.get("id"))[:160]
    record = await _record(db, request, admin, "outflow", target, {
        "reason": body.reason, "kind": body.kind if body.anchor else "carry", "hops": body.hops,
        "horizon_days": body.horizon_days, "min_amount": body.min_amount,
        **({"carry_from": body.carry.get("from_frame"), "carry_path": body.carry.get("path")} if body.carry else {})})
    hops = body.hops
    floor = body.min_amount if body.min_amount is not None else fo.DEFAULT_FLOOR
    if body.carry is not None:
        left = body.carry.get("hops")
        if left is not None:
            try:
                hops = max(1, min(hops, int(left)))       # none left at the border: the arrival is shown, nothing past it
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail="the carry's hops is not a whole number")
        if body.min_amount is None and body.carry.get("floor") is not None:
            floor = Decimal(str(body.carry["floor"]))
    walk = fo.Walk(FrameReaders(db), fo.Params(hops=hops, horizon=timedelta(days=body.horizon_days), floor=floor))
    result = await (walk.from_carry(body.carry) if body.carry is not None else walk.from_seed(body.kind, body.anchor))
    return {**result, "record": record}


@router.post("/made-whole", summary="Was the first transaction fully returned to its sender (admin, read-only)")
async def forensic_made_whole(
    body: MadeWholeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: models.Developer = Security(security.require_admin_flag("admin_platform")),
) -> Dict[str, Any]:
    local_frame, local_key = own_frame(), own_registry_key()
    peers = _peer_sides(body.peer_sides, local_frame, local_key)          # refused before anything is recorded or read
    if body.found_ids and body.kind != "route_id":
        raise HTTPException(status_code=422, detail="found ids are a route's legs: name them only with kind route_id")
    record = await _record(db, request, admin, "made_whole", body.anchor, {
        "reason": body.reason, "kind": body.kind, "side_only": body.side_only,
        "peer_sides": [[str(s.get("registry_key") or "")[:120], str(s.get("frame") or "")[:120]] for s in peers],
        **({"found_ids": body.found_ids} if body.found_ids else {})})
    readers = FrameReaders(db)
    more = {"found_ids": body.found_ids} if body.found_ids else {}       # a call without them reads as it always did
    side = {**await fv.read_side(readers, body.kind, body.anchor, **more), "registry_key": local_key or None}
    if body.side_only:
        return {"side": side, "record": record}
    verdict = fv.combine([side] + peers, body.kind, body.anchor, local=local_key or side.get("frame"))
    if body.kind == "route_id":
        verdict["found"] = list(side.get("found") or [])       # the legs this frame's side found, for the other sides
    return {**verdict, "record": record}
