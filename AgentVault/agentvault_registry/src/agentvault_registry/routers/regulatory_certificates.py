"""V0671 71-RG2 (order gwo_ac1ba35317820342333b06a5): the routes of regulatory certificates. The rules live in services/regulatory_certificates.py.

  ON A REGULATOR FRAME (REGULATOR_ROLE_ENABLED and a licence with the role)
  POST /api/v1/regulator/certificates                          its agent turns a decided, presence-proved approval into a certificate
  GET  /api/v1/admin/regulator/certificates                    the certificates it issued (admin_platform)
  POST /api/v1/admin/regulator/certificates/{hash}/deliver     deliver one again (admin_platform)
  POST /api/v1/admin/regulator/certificates/{hash}/withdraw    withdraw one, onto the signed list, pushed to the frame (admin_platform)
  GET  /.well-known/regulatory-certificates.json               the signed withdrawal list (public)
  GET  /api/v1/federation/regulatory-certificates/withdrawals  the same list, to a certified frame's compliance poll (federation identity)
  ON A CERTIFIED FRAME (REGULATORY_CERTIFICATES_MODE shadow or enforce)
  POST /api/v1/federation/regulatory-certificates              a regulator delivers a certificate (federation identity)
  POST /api/v1/federation/regulatory-certificates/withdrawals  a regulator pushes its withdrawal list (federation identity)
  ON A PARENT FRAME (V0679 79-OPD, while its REGULATORY_CERTIFICATES_MODE is not off)
  POST /api/v1/federation/regulatory-certificates/relay        a regulator delivers a certificate for one of this frame's operators; forwarded
  POST /api/v1/federation/regulatory-certificates/relay/withdrawals?operator=  a regulator's withdrawal list for one of its operators; forwarded
  GET  /api/v1/federation/regulatory-certificates/relay/withdrawals?issuer=    one of its operators pulls a regulator's list through it
  ON A CLOUD OPERATOR (V0679 79-OPD, REGULATORY_CERTIFICATES_MODE shadow or enforce)
  POST /api/v1/federation/regulatory-certificates/from-parent  its parent relays a certificate for it, verified here from signed documents
  POST /api/v1/federation/regulatory-certificates/from-parent/withdrawals  its parent relays a regulator's withdrawal list
  GET  /api/v1/admin/regulatory-certificates/held              the certificates this frame holds, live first, then withdrawn and expired, each with its state
                                                                 and the jurisdiction warning (admin_platform); the card and the cover read the live ones only
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, Query, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agentvault_registry import database, security
from agentvault_registry.core.federation_auth import require_peer_registry_identity
from agentvault_registry.services import regulatory_certificates as rc

router = APIRouter(tags=["Regulatory certificates"])
# V0675 75-RO: a regulator frame's officials hold the narrow admin_regulator flag, never platform admin; platform admin keeps working
_ADMIN = security.require_admin_flag_any("admin_regulator", "admin_platform")


class IssueIn(BaseModel):
    approval_id: str = Field(..., max_length=44, description="the approval card the official decided with presence, naming these facts' sha256")
    facts: Dict[str, Any] = Field(..., description="the certificate's facts exactly as approved (services/regulatory_certificates.validate_facts)")


class WithdrawIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=240)


async def _run(step, status: int = 200):
    try:
        out = await step
    except rc.CertRefusal as r:
        return JSONResponse(status_code=r.status, content={"code": r.code, "detail": r.sentence})
    return JSONResponse(status_code=status, content=out)


@router.post("/api/v1/regulator/certificates", status_code=201, summary="Issue a regulatory certificate from a decided approval (the regulator's agent)")
async def issue(body: IssueIn, agent=Depends(security.get_current_agent), db=Depends(database.get_db)):
    return await _run(rc.issue(db, agent, body.model_dump()), status=201)


@router.get("/api/v1/admin/regulator/certificates", summary="The regulatory certificates this registry issued (admin_regulator or admin_platform)")
async def issued(admin=Security(_ADMIN), db=Depends(database.get_db)):
    from sqlalchemy import select
    from agentvault_registry import models

    async def _step():
        await rc._own_role(db)
        rows = (await db.execute(select(models.IssuedCertificate).order_by(models.IssuedCertificate.issued_at.desc()).limit(200))).scalars().all()
        return {"certificates": [rc.public_issued(r) for r in rows]}
    return await _run(_step())


@router.post("/api/v1/admin/regulator/certificates/{cert_hash}/deliver", summary="Deliver an issued certificate again (admin_regulator or admin_platform)")
async def deliver_again(cert_hash: str, admin=Security(_ADMIN), db=Depends(database.get_db)):
    from agentvault_registry import models

    async def _step():
        held, _role = await rc._own_role(db)
        cert = await db.get(models.IssuedCertificate, str(cert_hash or "").lower())
        if cert is None or cert.withdrawn_at is not None:
            raise rc.CertRefusal(404, "not_found", "no live certificate with that hash was issued here")
        await rc.deliver(db, cert, held.jws)
        return rc.public_issued(cert)
    return await _run(_step())


@router.post("/api/v1/admin/regulator/certificates/{cert_hash}/withdraw", summary="Withdraw an issued certificate (admin_regulator or admin_platform)")
async def withdraw(cert_hash: str, body: WithdrawIn, admin=Security(_ADMIN), db=Depends(database.get_db)):
    return await _run(rc.withdraw(db, cert_hash, body.reason))


@router.get("/.well-known/regulatory-certificates.json", summary="The regulator's signed list of withdrawn certificates (public)")
async def withdrawals(db=Depends(database.get_db)):
    async def _step():
        await rc._own_role(db)
        return {"list": await rc.withdrawal_list(db)}
    return await _run(_step())


@router.post("/api/v1/federation/regulatory-certificates", summary="A regulator delivers a certificate to this frame")
async def receive(body: Dict[str, Any] = Body(...), peer_spiffe: str = Depends(require_peer_registry_identity), db=Depends(database.get_db)):
    return await _run(rc.receive(db, peer_spiffe, body))


@router.get("/api/v1/federation/regulatory-certificates/withdrawals", summary="The regulator's signed withdrawal list, over the federation lane")
async def withdrawals_over_the_lane(peer_spiffe: str = Depends(require_peer_registry_identity), db=Depends(database.get_db)):
    """V0679 79-CDW: the same signed list as /.well-known/regulatory-certificates.json, for a certified frame's compliance poll to pull
    with its federation identity (the push's path; it needs no internet egress)."""
    async def _step():
        await rc._own_role(db)
        return {"list": await rc.withdrawal_list(db)}
    return await _run(_step())


@router.post("/api/v1/federation/regulatory-certificates/withdrawals", summary="A regulator pushes its withdrawal list to this frame")
async def receive_withdrawals(body: Dict[str, Any] = Body(...), peer_spiffe: str = Depends(require_peer_registry_identity),
                              db=Depends(database.get_db)):
    return await _run(rc.receive_withdrawals(db, peer_spiffe, body))


@router.post(rc.RELAY_PATH, summary="A regulator delivers a certificate for one of this frame's operators (relayed to it)")
async def relay(body: Dict[str, Any] = Body(...), peer_spiffe: str = Depends(require_peer_registry_identity), db=Depends(database.get_db)):
    return await _run(rc.relay(db, peer_spiffe, body))


@router.post(rc.RELAY_WITHDRAWALS_PATH, summary="A regulator pushes its withdrawal list for one of this frame's operators (relayed to it)")
async def relay_withdrawals(body: Dict[str, Any] = Body(...), operator: str = Query(..., max_length=120),
                            peer_spiffe: str = Depends(require_peer_registry_identity), db=Depends(database.get_db)):
    return await _run(rc.relay_withdrawals(db, peer_spiffe, operator, body))


@router.get(rc.RELAY_WITHDRAWALS_PATH, summary="One of this frame's operators pulls a regulator's signed withdrawal list through it")
async def relay_withdrawals_pull(issuer: str = Query(..., max_length=255), peer_spiffe: str = Depends(require_peer_registry_identity),
                                 db=Depends(database.get_db)):
    return await _run(rc.relay_withdrawals_pull(db, peer_spiffe, issuer))


@router.post(rc.FROM_PARENT_PATH, summary="The parent frame relays a regulator's certificate for this operator")
async def from_parent(body: Dict[str, Any] = Body(...), peer_spiffe: str = Depends(require_peer_registry_identity), db=Depends(database.get_db)):
    return await _run(rc.receive_from_parent(db, peer_spiffe, body))


@router.post(rc.FROM_PARENT_WITHDRAWALS_PATH, summary="The parent frame relays a regulator's withdrawal list for this operator")
async def from_parent_withdrawals(body: Dict[str, Any] = Body(...), peer_spiffe: str = Depends(require_peer_registry_identity),
                                  db=Depends(database.get_db)):
    return await _run(rc.receive_withdrawals_from_parent(db, peer_spiffe, body))


@router.get("/api/v1/admin/regulatory-certificates/held", summary="The regulatory certificates this frame holds (admin_regulator or admin_platform)")
async def held(admin=Security(_ADMIN), db=Depends(database.get_db)):
    async def _step():
        rc._require_receiving()
        rows, total = await rc.all_held(db)
        return {"mode": rc.mode(), "certificates": [rc.held_view(r) for r in rows], "total": total, "truncated": total > len(rows)}
    return await _run(_step())
