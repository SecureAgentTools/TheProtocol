"""V0671 71-A1 (order gwo_bc797b0dc3a1650e20590841): the audit grant's routes. The rules live in services/audit_grants.py; these only carry them.

  POST /api/v1/audit-grants                     issue one (a developer for themself; an organization's owner for it)
  GET  /api/v1/audit-grants                     the grants about me (my account, my organizations) and the grants I hold
  GET  /api/v1/audit-grants/{grant_id}          one grant with every read served under it (the audited side and the grantee)
  POST /api/v1/audit-grants/{grant_id}/revoke   end it (the audited side; the grantee may return it)
  GET  /api/v1/audit-grants/{grant_id}/evidence V0671 71-A6: the signed manifest of the grant's reads (the audited side and the grantee)
  PUT  /api/v1/audit-grants/{grant_id}/opening-key  V0671 71-A7: the grantee names the key openings are sealed to
  POST /api/v1/audit-grants/{grant_id}/openings V0671 71-A7: the grantee asks for one attestation's opening
  GET  /api/v1/agent/audit-openings             V0671 71-A7: the openings asked of this agent; POST .../{id} delivers one, sealed
  GET  /api/v1/audit/{grant_id}                 the reads the grant's scope serves (its grantee)
  GET  /api/v1/audit/{grant_id}/{read}          one read, logged before it is served (its grantee)
  POST /api/v1/audit-passport/read              V0671 71-A3: read a grant held on ANOTHER registry, through this one (your home)
  POST /api/v1/federation/audit-read            V0671 71-A3: a peer relays its developer's read with their signed card (services/audit_passport.py)

`AUDIT_GRANTS_MODE=off` (the default): every one answers 404.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agentvault_registry import database
from agentvault_registry.core.federation_auth import require_peer_registry_identity
from agentvault_registry.security import get_current_agent, get_current_developer
from agentvault_registry.services import audit_grants as ag
from agentvault_registry.services.agent_home_routes import asks_agent_home  # V0688 88-WA

router = APIRouter(tags=["Audit grants"])


class IssueIn(BaseModel):
    scope_kind: str = Field(..., max_length=24, description="developer (your own account), organization (one you own), or frame_money / "
                                                          "frame_compliance (an administrator with admin_platform and a presence proof)")
    scope_ref: Optional[str] = Field(None, max_length=64, description="the organization's id (an organization grant)")
    grantee_developer_id: Optional[int] = Field(None, description="the auditor: a developer of this registry, by id")
    grantee_handle: Optional[str] = Field(None, max_length=64, description="or by handle")
    grantee_remote_registry: Optional[str] = Field(None, max_length=255, description="an auditor on another registry: that registry's name")
    grantee_remote_identity: Optional[str] = Field(None, max_length=255, description="and their id there (as their home's card names it)")
    purpose: str = Field(..., max_length=500)
    reference: Optional[str] = Field(None, max_length=200, description="an engagement or a warrant number")
    expires_in_days: int = Field(..., ge=1, le=ag.MAX_DAYS)
    totp_code: Optional[str] = Field(None, max_length=12, description="a frame-wide grant: your two-factor code (the presence proof)")


class RevokeIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=ag.REASON_MAX)


def _refused(r: ag.AuditRefusal) -> JSONResponse:
    return JSONResponse(status_code=r.status, content={"code": r.code, "detail": r.sentence}, headers=r.headers or None)


async def _run(step, status: int = 200):
    try:
        out = await step
    except ag.AuditRefusal as r:
        return _refused(r)
    # V0691 90-SM C8: the response's bytes are made beside the worker's event loop, and the route hands them out as they are
    return await asyncio.to_thread(JSONResponse, status_code=status, content=out)


@router.post("/api/v1/audit-grants", status_code=201, summary="Give an auditor read access to your account or your organization (an audit grant)")
async def issue(body: IssueIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(ag.issue(db, developer, body.model_dump()), status=201)


@router.get("/api/v1/audit-grants", summary="Audit grants about you and audit grants you hold")
async def list_mine(developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(ag.list_for(db, developer))


@router.get("/api/v1/audit-grants/{grant_id}", summary="One audit grant with every read served under it")
async def detail(grant_id: str, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(ag.detail(db, developer, grant_id))


@router.get("/api/v1/audit-grants/{grant_id}/evidence", summary="The signed manifest of an audit grant's reads, to check offline with the answers")
async def evidence(grant_id: str, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    from agentvault_registry.services import audit_evidence
    return await _run(audit_evidence.manifest(db, developer, grant_id))


class OpeningKeyIn(BaseModel):
    opening_key: str = Field(..., max_length=64, description="your X25519 public key, base64 (32 bytes): openings are sealed to it")


class OpeningAskIn(BaseModel):
    attestation_id: str = Field(..., max_length=36, description="the attestation whose commitment you ask to see opened")


class SealedIn(BaseModel):
    sealed: Dict[str, Any] = Field(..., description="the opening sealed to the grant's key with HPKE (RFC 9180): {alg, enc, ct} (theprotocol-sdk seals it)")


@router.put("/api/v1/audit-grants/{grant_id}/opening-key", summary="Name the key openings are sealed to (the grantee)")
async def opening_key(grant_id: str, body: OpeningKeyIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    from agentvault_registry.services import audit_openings
    return await _run(audit_openings.set_key(db, developer, grant_id, body.opening_key))


@router.post("/api/v1/audit-grants/{grant_id}/openings", status_code=201,
             summary="Ask for the opening of one attestation's commitment (the grantee)")
async def ask_opening(grant_id: str, body: OpeningAskIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    from agentvault_registry.services import audit_openings
    return await _run(audit_openings.request(db, developer, grant_id, body.attestation_id), status=201)


@router.get("/api/v1/agent/audit-openings", summary="The openings auditors ask of this agent, with the key to seal each to")
async def openings_for_me(agent=Depends(get_current_agent), db=Depends(database.get_db)):
    from agentvault_registry.services import audit_openings
    return await _run(audit_openings.pending(db, agent))


@router.post("/api/v1/agent/audit-openings/{opening_id}", summary="Deliver an opening, sealed to the grant's key (the attestation's agent)")
async def deliver_opening(opening_id: str, body: SealedIn, agent=Depends(get_current_agent), db=Depends(database.get_db)):
    from agentvault_registry.services import audit_openings
    return await _run(audit_openings.deliver(db, agent, opening_id, body.sealed))


@router.post("/api/v1/audit-grants/{grant_id}/revoke", summary="End an audit grant (the audited side, or its grantee)")
async def revoke(grant_id: str, body: RevokeIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(ag.revoke(db, developer, grant_id, body.reason))


@router.get("/api/v1/audit/{grant_id}", summary="The reads an audit grant serves (its grantee)")
async def reads_available(grant_id: str, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    async def _step():
        d = await ag.detail(db, developer, grant_id)
        if d.get("grantee_developer_id") != developer.id:
            raise ag.AuditRefusal(404, "not_found", ag.NOT_FOUND)
        return {"grant_id": d["id"], "scope_kind": d["scope_kind"], "state": d["state"], "reads": d["reads_available"]}
    return await _run(_step())


@router.get("/api/v1/audit/{grant_id}/{read_name}", summary="One read under an audit grant, logged before it is served (its grantee)")
async def read(grant_id: str, read_name: str, request: Request, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(ag.serve_read(db, developer, grant_id, read_name, endpoint=request.url.path, params=dict(request.query_params)))


class RemoteReadIn(BaseModel):
    registry: str = Field(..., max_length=255, description="the registry the grant is on")
    grant_id: str = Field(..., max_length=40)
    read: str = Field(..., max_length=64)
    agent_did: Optional[str] = Field(None, max_length=255, description="the agent that carries your card (else your first active one)")
    params: Optional[Dict[str, str]] = Field(None, description="the read's question, for a read that takes one (its keys and bounds: the read's own)")


async def _passport_answer(out):
    status, body = out
    return await asyncio.to_thread(JSONResponse, status_code=status, content=body)


@router.post("/api/v1/audit-passport/read", summary="Read an audit grant you hold on another registry, through this registry (your home)")
async def remote_read(body: RemoteReadIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    from agentvault_registry.services import audit_passport
    return await _passport_answer(await audit_passport.relay_read(db, developer, body.registry, body.grant_id, body.read, body.agent_did,
                                                            body.params))


@router.post("/api/v1/federation/audit-read", summary="A peer registry relays its developer's read under an audit grant, with their signed card")
@asks_agent_home("dev_card", via="helper", through=("services.audit_passport:accept_read",))   # asks the function for the card's agent
async def federation_audit_read(body: Dict[str, Any] = Body(...), peer_spiffe: str = Depends(require_peer_registry_identity),
                                db=Depends(database.get_db)):
    from agentvault_registry.services import audit_passport
    return await _passport_answer(await audit_passport.accept_read(db, peer_spiffe, body))
