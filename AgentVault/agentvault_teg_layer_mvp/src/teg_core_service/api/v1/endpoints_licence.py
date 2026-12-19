"""V0685 85-B3: the licence copy's admin route on this TEG, mounted under /api/v1/admin.

  POST /licence/partner-stop   the registry names the trust domains of a partner root's frames right after its
                               treaty with this frame was withdrawn: they start no move and read nothing here from the
                               next request on, on every worker (core/partner_stop, kept in this TEG's database until a
                               time), and this worker reads the registry's verdicts again at once (core/licence_gate). A
                               move such a frame already made is still answered. It only ever refuses more. V0686 86-TX:
                               while the treaty winds down a move that names its reservation still runs
                               (core/fx_reservations); `ended` (a sever, an emergency withdrawal) stops those as well
                               and closes the frames' reservations.
  POST /licence/partner-hold   V0685 85-B3X: before the registry imports the bundle of a partner root's frame into
                               this frame's SPIRE server it holds that frame's trust domain here: every worker binds
                               every forwarded certificate to a CA of its own trust domain from stale_seconds() after the
                               commit on (core/partner_hold); the answer says how long to wait for that (ready_in).
  GET  /licence/partner-hold   the holds, and whether this worker's binding is on.
They move no unit (core/ledger_gate NO_VALUE), and the admin scope lets no peer frame and no other owner reach them
(core/internal_auth): only this frame's own identities.
"""
import asyncio
import time
from typing import Annotated, Any, Dict, List

from fastapi import APIRouter, Depends, Security
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.status import HTTP_422_UNPROCESSABLE_ENTITY

from ...core import licence_gate, partner_fence, partner_hold, partner_stop
from ...core.error_handling import ErrorCode, TEGException
from ...core.security import verify_admin_token
from ...database.db_session import get_db

router = APIRouter()


class PartnerStopRequest(BaseModel):
    trust_domains: List[str] = Field(..., min_length=1, max_length=partner_stop.MAX_DOMAINS)
    seconds: int = Field(partner_stop.STOP_SECONDS_DEFAULT, ge=partner_stop.STOP_SECONDS_MIN,
                         le=partner_stop.STOP_SECONDS_MAX)
    ended: bool = Field(False, description="The treaty has ended: a move that names its reservation is stopped as well")


@router.post("/licence/partner-stop")
async def licence_partner_stop(request: PartnerStopRequest, is_admin: Annotated[bool, Security(verify_admin_token)],
                               db: Session = Depends(get_db)) -> Dict[str, Any]:
    why = partner_stop.valid_domains(request.trust_domains)
    if why:
        raise TEGException(status_code=HTTP_422_UNPROCESSABLE_ENTITY, error_code=ErrorCode.VALIDATION_INVALID_INPUT,
                           message=f"licence/partner-stop: {why}")
    kept = partner_stop.stop(db, request.trust_domains, request.seconds)
    ended = partner_stop.stop(db, request.trust_domains, request.seconds, ended=True) if request.ended else {}
    refreshed = await licence_gate.refresh_and_keep()
    return {"stopped": {td: int(end) for td, end in sorted(kept.items())}, "refreshed": bool(refreshed),
            "ended": {td: int(end) for td, end in sorted(ended.items())},
            "partner": sorted(licence_gate._STATE.get("partner") or ()),
            "draining": sorted(licence_gate._STATE.get("draining") or ())}


class PartnerHoldRequest(BaseModel):
    trust_domains: List[str] = Field(..., min_length=1, max_length=partner_hold.MAX_DOMAINS)


@router.post("/licence/partner-hold")
async def licence_partner_hold(request: PartnerHoldRequest, is_admin: Annotated[bool, Security(verify_admin_token)],
                               db: Session = Depends(get_db)) -> Dict[str, Any]:
    why = partner_hold.valid_domains(request.trust_domains)
    if why:
        raise TEGException(status_code=HTTP_422_UNPROCESSABLE_ENTITY, error_code=ErrorCode.VALIDATION_INVALID_INPUT,
                           message=f"licence/partner-hold: {why}")
    kept = partner_hold.hold(db, request.trust_domains)
    committed_at = time.time()
    await asyncio.to_thread(partner_hold.read_once)
    return {"held": {td: int(first) for td, first in sorted(kept.items())},
            "ready_in": partner_hold.ready_in(kept, request.trust_domains, committed_at=committed_at),
            "stale_seconds": partner_hold.stale_seconds(), "binding_on": partner_fence.binding_on()}


@router.get("/licence/partner-hold")
async def licence_partner_hold_status(is_admin: Annotated[bool, Security(verify_admin_token)]) -> Dict[str, Any]:
    return {**partner_hold.status(), "binding_on": partner_fence.binding_on()}
