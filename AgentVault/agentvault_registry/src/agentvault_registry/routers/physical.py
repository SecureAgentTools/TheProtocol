"""V0683 83-PH: the registry's routes for machines behind a proxy. Thin: the rules are in the services named.

  GET    /api/v1/agents/{did}/owner-freeze          owner: the freeze's state, and the methods that can lift it
  POST   /api/v1/agents/{did}/owner-freeze          owner, signed in, with the confirm: freeze the agent (OWNER_SUSPEND_MODE)
  POST   /api/v1/agents/{did}/owner-freeze/lift     owner, signed in, with presence from a method older than the freeze
  GET    /api/v1/agents/{did}/safe-park             owner: freeze only, or freeze and a park request
  PUT    /api/v1/agents/{did}/safe-park             owner, signed in: choose
  POST   /api/v1/evidence-anchors                   no token: an anchor signed by the agent's pinned evidence key
  GET    /api/v1/agents/me/evidence-anchors         agent: its own anchors and keys (what verification reads)
  GET    /api/v1/agents/{did}/evidence-anchors      owner: the same
  DELETE /api/v1/agents/{did}/evidence-key          owner, signed in: retire the pinned key
  DELETE /api/v1/admin/agents/{did}/evidence-key    administrator: retire the pinned key

Nothing here is a safety function: a freeze is economic, a park request advisory, and a machine's own controller and
emergency stop decide how it comes to rest. The anchors and safe-park are offered only where MACHINE_PROXY_MODE is on
(core/machine_proxy_mode); the freeze only where OWNER_SUSPEND_MODE is on.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, Request, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agentvault_registry import database, models, security
from agentvault_registry.core.machine_proxy_mode import machine_proxy_on
from agentvault_registry.security import get_current_agent, get_current_developer
from agentvault_registry.services import evidence_anchors as ea
from agentvault_registry.services import owner_freeze as of
from agentvault_registry.services import physical_presence as pp
from agentvault_registry.services import safe_park

router = APIRouter(tags=["Physical"])


class FreezeIn(BaseModel):
    confirm: bool = Field(..., description="true: the owner confirmed the freeze")
    reason: str = Field("", max_length=200)


class LiftIn(BaseModel):
    totp_code: Optional[str] = Field(None, max_length=12)
    challenge_id: Optional[str] = Field(None, max_length=44)


class SafeParkIn(BaseModel):
    park: bool


def _refused(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "detail": detail})


@router.get("/api/v1/agents/{did}/owner-freeze", summary="Whether the owner froze an agent, and how to lift it")
async def freeze_state(did: str, developer: models.Developer = Depends(get_current_developer),
                       db: Any = Depends(database.get_db)):
    try:
        agent = await of.owned_agent(db, did, developer)
        return await of.status(db, developer, agent)
    except of.FreezeError as e:
        return e.response()


@router.post("/api/v1/agents/{did}/owner-freeze", summary="The owner freezes their own agent (economic: money and authority)")
async def freeze(did: str, body: FreezeIn, developer: models.Developer = Depends(get_current_developer),
                 db: Any = Depends(database.get_db)):
    try:
        agent = await of.owned_agent(db, did, developer)
        if not body.confirm:
            return _refused(422, "confirm_needed", "Confirm the freeze (confirm: true): nothing changed")
        return await of.place(db, developer, agent, reason=body.reason)
    except of.FreezeError as e:
        return e.response()


@router.post("/api/v1/agents/{did}/owner-freeze/lift", summary="The owner lifts their freeze, with presence")
async def lift(did: str, body: LiftIn, developer: models.Developer = Depends(get_current_developer),
               db: Any = Depends(database.get_db)):
    try:
        agent = await of.owned_agent(db, did, developer)
        return await of.lift(db, developer, agent, totp_code=body.totp_code, challenge_id=body.challenge_id)
    except of.FreezeError as e:
        return e.response()
    except pp.PresenceError as e:
        return e.response()


@router.get("/api/v1/agents/{did}/safe-park", summary="Freeze only, or freeze and a park request")
async def safe_park_get(did: str, developer: models.Developer = Depends(get_current_developer),
                        db: Any = Depends(database.get_db)):
    try:
        agent = await of.owned_agent(db, did, developer)
    except of.FreezeError as e:
        return e.response()
    on = await safe_park.choice(db, agent.did)
    return {"agent_did": agent.did, "offered": machine_proxy_on(),
            "safe_park": "freeze_and_park" if on else "freeze_only", "park": on,
            "park_deadline_s": safe_park.deadline_s(),
            "note": "a park request is advisory: the machine's controller decides how it comes to rest"}


@router.put("/api/v1/agents/{did}/safe-park", summary="Choose freeze only, or freeze and a park request")
async def safe_park_put(did: str, body: SafeParkIn, developer: models.Developer = Depends(get_current_developer),
                        db: Any = Depends(database.get_db)):
    try:
        agent = await of.owned_agent(db, did, developer)
    except of.FreezeError as e:
        return e.response()
    if not machine_proxy_on():
        return _refused(409, "safe_park_off", "A park request is not offered on this registry (MACHINE_PROXY_MODE): "
                                              "nothing changed")
    if pp.credential() == "api_key":
        return _refused(403, "safe_park_api_key", "The owner chooses this signed in, never with an API key: nothing changed")
    await safe_park.set_choice(db, agent.did, body.park, developer.id)
    await db.commit()
    from agentvault_registry.services.admin_audit import _log_action
    await _log_action(db, prefix="owner_freeze", action="safe_park_choice", actor_type="developer",
                      actor_id=str(developer.id), target_type="agent", target_id=agent.did,
                      details={"park": body.park})
    return {"agent_did": agent.did, "safe_park": "freeze_and_park" if body.park else "freeze_only", "park": body.park}


@router.post("/api/v1/evidence-anchors", summary="An evidence anchor signed by the agent's pinned key (no token)")
async def signed_anchor(request: Request, db: Any = Depends(database.get_db)):
    if not machine_proxy_on():
        return _refused(404, "anchors_off", "Evidence anchors are not taken on this registry")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > ea.MAX_BYTES:
        return _refused(413, "too_large", f"An anchor is at most {ea.MAX_BYTES} bytes")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > ea.MAX_BYTES:
            return _refused(413, "too_large", f"An anchor is at most {ea.MAX_BYTES} bytes")
    try:
        body = json.loads(bytes(raw))
    except ValueError:
        body = None
    try:
        agent, out = await ea.take_signed(db, body)
    except ea.AnchorRefused as r:
        if r.status == 429:
            return JSONResponse(status_code=429, headers={"Retry-After": str(ea.min_interval_s())},
                                content={"code": "anchor_rate", "detail": f"At most one anchor per agent every "
                                                                          f"{ea.min_interval_s()} s: this one was not taken"})
        if r.status == 409:
            return _refused(409, "anchor_with_report", "This agent can report: its anchor goes with its status report. "
                                                       "This one was not taken")
        return JSONResponse(status_code=401, content=ea.REFUSAL, media_type="application/problem+json")
    from agentvault_registry.services import proxy_status
    await proxy_status.merge_machine(db, agent.did, body.get("machine"), body.get("park"))
    await safe_park.note_report(db, agent.did, body.get("park"), body.get("machine"))
    await db.commit()
    out["state"] = await safe_park.state(db, agent)
    return out


@router.get("/api/v1/agents/me/evidence-anchors", summary="The calling agent's evidence anchors and keys")
async def my_anchors(agent: models.Agent = Security(get_current_agent), db: Any = Depends(database.get_db)):
    return await ea.listing(db, agent.did)


@router.get("/api/v1/agents/{did}/evidence-anchors", summary="An agent's evidence anchors and keys, to its owner")
async def owner_anchors(did: str, developer: models.Developer = Depends(get_current_developer),
                        db: Any = Depends(database.get_db)):
    try:
        agent = await of.owned_agent(db, did, developer)
    except of.FreezeError as e:
        return e.response()
    return await ea.listing(db, agent.did)


@router.delete("/api/v1/agents/{did}/evidence-key", summary="Retire an agent's pinned evidence key (owner)")
async def owner_retire_key(did: str, developer: models.Developer = Depends(get_current_developer),
                           db: Any = Depends(database.get_db)):
    try:
        agent = await of.owned_agent(db, did, developer)
    except of.FreezeError as e:
        return e.response()
    if pp.credential() == "api_key":
        return _refused(403, "evidence_key_api_key", "The owner retires a key signed in, never with an API key: nothing "
                                                     "changed")
    return await _retire(db, agent.did, f"owner:{developer.id}", developer)


@router.delete("/api/v1/admin/agents/{did}/evidence-key", summary="Retire an agent's pinned evidence key (administrator)")
async def admin_retire_key(did: str, admin: models.Developer = Security(security.require_admin_flag("admin_enforcement")),
                           db: Any = Depends(database.get_db)):
    return await _retire(db, did, f"admin:{admin.id}", admin)


async def _retire(db: Any, did: str, by: str, dev: models.Developer) -> Any:
    key_id = await ea.retire_key(db, did, by)
    if key_id is None:
        return _refused(404, "no_key", "No evidence key is pinned for this agent")
    await db.commit()
    from agentvault_registry.services.admin_audit import _log_action
    await _log_action(db, prefix="evidence_anchor", action="retire_key", actor_type="developer", actor_id=str(dev.id),
                      target_type="agent", target_id=did, details={"key_id": key_id, "by": by})
    return {"agent_did": did, "retired": key_id,
            "note": "anchors under this key are refused from now on; the next anchor with the agent's token pins a new key"}
