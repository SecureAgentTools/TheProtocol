"""V0677 77-R5 (order gwo_3629d0590adc13edc799a18e; DESIGN_2026-11-25_INHOUSE_WORK.md, part R5): the routes of services/declared_links.py.

    GET    /api/v1/developers/me/declared-links                   your accounts on other registries (every state) and the owner-reference press
    POST   /api/v1/developers/me/declared-links                   the press: {home, developer_ref}; live once that account's own press comes back
    DELETE /api/v1/developers/me/declared-links/{link_id}         taking it back: one press, the other registry is told
    PUT    /api/v1/developers/me/owner-reference                  {consent}: your agents' bids to other registries carry your number at home
    GET    /api/v1/organizations/{org_id}/declared-firms          the organization's firms on other registries (its owner)
    POST   /api/v1/organizations/{org_id}/declared-firms          its owner's press: {home, org_id}; live once that firm's owner presses
    DELETE /api/v1/organizations/{org_id}/declared-firms/{link_id}   its owner takes it back
    POST   /api/v1/federation/declared-links                      another registry's signed statement of its own account's press (peers)

Every route answers only where DECLARED_LINKS_ENABLED is on; off, each answers 403 with the switch's sentence before the body is read, and the
router is left out of the OpenAPI schema (main.py mounts it with include_in_schema from the switch). Nothing here moves a unit or refuses work.
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Request, Security, status
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from agentvault_registry import models
from agentvault_registry.core.federation_auth import require_peer_registry_identity
from agentvault_registry.database import get_db
from agentvault_registry.security import get_current_developer
from agentvault_registry.services import declared_links as dl


def require_served() -> None:
    if not dl.enabled():
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=dl.SWITCHED_OFF)


def served() -> bool:
    return dl.enabled()


class _SwitchFirstRoute(APIRoute):
    """Asks the switch before FastAPI reads the credential, the path or the body: under off every request gets the switch's 403."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def switch_first(request: Request):
            require_served()
            return await handler(request)
        return switch_first


router = APIRouter(tags=["Declared links"], route_class=_SwitchFirstRoute, dependencies=[Depends(require_served)])


class LinkIn(BaseModel):
    home: str = Field(..., min_length=1, max_length=255, description="The other registry, by its name, its address or its identity.")
    developer_ref: str = Field(..., min_length=1, max_length=20, description="Your developer number on that registry.")


class FirmIn(BaseModel):
    home: str = Field(..., min_length=1, max_length=255, description="The other registry, by its name, its address or its identity.")
    org_id: str = Field(..., min_length=1, max_length=64, description="The organization's id on that registry.")


class ConsentIn(BaseModel):
    consent: bool


def _answer(result) -> JSONResponse:
    code, body = result
    return JSONResponse(status_code=code, content=body)


@router.get("/api/v1/developers/me/declared-links", summary="Your accounts on other registries, as both registries confirmed them")
async def my_links(developer: models.Developer = Security(get_current_developer), db=Depends(get_db)):
    me = await db.get(models.Developer, developer.id)
    return {"links": await dl.links_of(db, kind="developer", local=developer.id), "owner_reference": dl.consent_view(me)}


@router.post("/api/v1/developers/me/declared-links", summary="Link your account on another registry (live once that account confirms there)")
async def declare_link(body: LinkIn, developer: models.Developer = Security(get_current_developer), db=Depends(get_db)):
    return _answer(await dl.declare(db, kind="developer", local=developer.id, home=body.home, ref=body.developer_ref))


@router.delete("/api/v1/developers/me/declared-links/{link_id}", summary="Take a linked account back (the other registry is told)")
async def withdraw_link(link_id: str = Path(..., min_length=4, max_length=40), developer: models.Developer = Security(get_current_developer),
                        db=Depends(get_db)):
    return _answer(await dl.withdraw(db, kind="developer", local=developer.id, link_id=link_id))


@router.put("/api/v1/developers/me/owner-reference",
            summary="Let your agents' bids to other registries state your developer number here (or stop)")
async def set_owner_reference(body: ConsentIn, developer: models.Developer = Security(get_current_developer), db=Depends(get_db)):
    return await dl.set_owner_reference_consent(db, developer.id, body.consent)


async def _owned_org(db: Any, org_id: str, developer: models.Developer) -> models.Organization:
    org = await db.get(models.Organization, org_id)
    if org is None or not org.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such organization")
    if org.owner_id != developer.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="only the organization's owner names its firms on other registries")
    return org


@router.get("/api/v1/organizations/{org_id}/declared-firms", summary="The organization's firms on other registries (its owner)")
async def org_firms(org_id: str = Path(..., min_length=1, max_length=64), developer: models.Developer = Security(get_current_developer),
                    db=Depends(get_db)):
    await _owned_org(db, org_id, developer)
    return {"firms": await dl.links_of(db, kind="organization", local=org_id)}


@router.post("/api/v1/organizations/{org_id}/declared-firms",
             summary="Name the organization's firm on another registry (its owner; live once that firm's owner confirms there)")
async def declare_firm(org_id: str, body: FirmIn, developer: models.Developer = Security(get_current_developer), db=Depends(get_db)):
    await _owned_org(db, org_id, developer)
    return _answer(await dl.declare(db, kind="organization", local=org_id, home=body.home, ref=body.org_id))


@router.delete("/api/v1/organizations/{org_id}/declared-firms/{link_id}", summary="Take a declared firm back (its owner; the other registry is told)")
async def withdraw_firm(org_id: str, link_id: str = Path(..., min_length=4, max_length=40),
                        developer: models.Developer = Security(get_current_developer), db=Depends(get_db)):
    await _owned_org(db, org_id, developer)
    return _answer(await dl.withdraw(db, kind="organization", local=org_id, link_id=link_id))


@router.post("/api/v1/federation/declared-links", summary="Another registry states its own account's press for a declared link (peer registries)")
async def federation_statement(body: Dict[str, Any] = Body(...), peer_spiffe: str = Depends(require_peer_registry_identity), db=Depends(get_db)):
    return _answer(await dl.receive(db, peer_spiffe, body))
