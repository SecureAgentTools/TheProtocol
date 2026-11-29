"""V0677 77-B1 (order gwo_4dc3de3b1963d721b364bffb; sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4, part B1): the backlog's routes.
Thin: every rule lives in services/backlog.py. A refusal answers its status with {"code", "detail"}, as the code change routes do.

  GET  /api/v1/backlog                                the protocol's backlog, public (?organization_id= an organization's, its members alone),
                                                      filtered by kind, size, state and path, with the count of each filter's values
  GET  /api/v1/backlog/{item_id}                      one item (an organization's: its members; a security-sensitive one: its deciders
                                                      alone, until the release that carried its fix is recorded)
  GET  /api/v1/developers/me/backlog                  the tab: the protocol's backlog and the backlog of every organization the person
                                                      belongs to; no linked account answers 403 with the sentence, a paused one reads
  POST /api/v1/backlog                                propose an item (a linked, active account)
  POST /api/v1/backlog/{item_id}/hands                raise a hand, "I would take this": once per person, no weight, no vote
  POST /api/v1/backlog/{item_id}/accept               a decider accepts a proposed item
  POST /api/v1/backlog/{item_id}/drop                 a decider drops an item before it is scheduled, with a reason
  POST /api/v1/backlog/{item_id}/security-sensitive   its proposer or a decider marks it: only its deciders see it until its fix ships
  POST /api/v1/backlog/{item_id}/shipped              a decider records the release that carried it (the item is done)
On a HOME registry, a passport contributor's own, relayed to the registry that governs code (services/code_passport.relay_for_developer):
  GET  /api/v1/developers/me/code-passport/backlog    the tab, as the governing registry answers it for them
  POST /api/v1/code-passport/backlog                  propose a protocol item there
  POST /api/v1/code-passport/backlog/{item_id}/hands  raise a hand there
CODE_BACKLOG_ENABLED (off unless set): off, every route answers 403 with the switch's sentence before the body is read, and main.py leaves the
routes out of the OpenAPI schema. No route here moves a unit or posts an order: scheduling is part B2's.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from agentvault_registry import database
from agentvault_registry.security import get_current_developer, get_current_developer_optional
from agentvault_registry.services import backlog as bl
from agentvault_registry.services import code_passport


def served() -> bool:
    return bl.enabled()


class _SwitchFirstRoute(APIRoute):
    """Asks the switch before FastAPI reads the path, the query or the body: under off every request gets the switch's 403."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def switch_first(request: Request):
            if not bl.enabled():
                return JSONResponse(status_code=403, content={"code": "switched_off", "detail": bl.SWITCHED_OFF})
            return await handler(request)
        return switch_first


router = APIRouter(tags=["Backlog"], route_class=_SwitchFirstRoute)


class ProposeIn(BaseModel):
    """A member the rail does not know is refused (422), never dropped: a misspelled suggested_bounty would otherwise make an item with no
    suggested bounty (the review of 77-B1)."""
    model_config = ConfigDict(extra="forbid")
    scope: str = Field(..., max_length=16, description="protocol, or organization")
    organization_id: Optional[str] = Field(None, max_length=64, description="the organization, for its backlog")
    code_distribution: Optional[str] = Field(None, max_length=40, description="the slug of one of the organization's release lines; "
                                             "where it has several, one is named, and its only line is taken")
    title: str = Field(..., max_length=bl.MAX_TITLE)
    problem: str = Field(..., max_length=bl.MAX_PROBLEM)
    proof: str = Field(..., max_length=bl.MAX_PROOF, description="what proves it done, in words")
    proof_test: Optional[Dict[str, Any]] = Field(None, description="what proves it done as a machine checks it: {agreement: a "
                                                 "theprotocol.acceptance/1 document} or {template_version_id: a work type's template version}")
    paths: Optional[List[str]] = Field(None, max_length=bl.MAX_PATHS, description="the paths it would touch")
    kind: str = Field(..., max_length=16, description=", ".join(bl.KINDS))
    size: str = Field(..., max_length=2, description=", ".join(bl.SIZES))
    suggested_bounty: Optional[float] = Field(None, description="a plain number, no unit: nothing is locked until the item is scheduled")
    security_sensitive: Optional[bool] = Field(None, description="seen only by its deciders until its fix ships")


class DropIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(..., max_length=bl.MAX_REASON)


class ShippedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    release: str = Field(..., max_length=bl.MAX_RELEASE, description="the release that carried it, such as V0678 or V0678_<line>")


def _filters(scope: Optional[str] = Query(None, max_length=16, description="protocol, or organization"),
             organization_id: Optional[str] = Query(None, max_length=64, description="one organization's backlog (its members alone)"),
             kind: Optional[str] = Query(None, max_length=16), size: Optional[str] = Query(None, max_length=2),
             state: Optional[str] = Query(None, max_length=16), path: Optional[str] = Query(None, max_length=300),
             limit: int = Query(bl.PAGE_DEFAULT, ge=1, le=bl.PAGE_MAX), offset: int = Query(0, ge=0, le=1_000_000)) -> Dict[str, Any]:
    return {"scope": scope, "organization_id": organization_id, "kind": kind, "size": size, "state": state, "path": path,
            "limit": limit, "offset": offset}


def _refused(r: bl.BacklogRefusal) -> JSONResponse:
    return JSONResponse(status_code=r.status, content=r.body())


def _actor(developer: Any) -> bl.Actor:
    return bl.Actor(key=developer.id, developer=developer)


async def _run(step, status: int = 200):
    try:
        out = await step
    except bl.BacklogRefusal as r:
        return _refused(r)
    return out if status == 200 else JSONResponse(status_code=status, content=out)


def _relayed(result) -> JSONResponse:
    status, body = result
    return JSONResponse(status_code=status, content=body)


@router.get("/api/v1/backlog", summary="The protocol's backlog (public), or an organization's (its members alone)")
async def list_backlog(f: Dict[str, Any] = Depends(_filters), reader=Depends(get_current_developer_optional), db=Depends(database.get_db)):
    return await _run(bl.list_items(db, reader, f))


@router.get("/api/v1/developers/me/backlog", summary="Your backlog tab: the protocol's and your organizations' (a linked code host account)")
async def my_backlog(f: Dict[str, Any] = Depends(_filters), developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(bl.my_backlog(db, _actor(developer), f))


@router.get("/api/v1/backlog/{item_id}", summary="One backlog item")
async def read_item(item_id: str, reader=Depends(get_current_developer_optional), db=Depends(database.get_db)):
    return await _run(bl.read_item(db, reader, item_id))


@router.post("/api/v1/backlog", status_code=201, summary="Propose a backlog item (a linked, active code host account)")
async def propose(body: ProposeIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(bl.propose(db, _actor(developer), body.model_dump()), 201)


@router.post("/api/v1/backlog/{item_id}/hands", status_code=201, summary="Raise a hand on an item: I would take this (once per person)")
async def raise_hand(item_id: str, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(bl.raise_hand(db, _actor(developer), item_id), 201)


@router.post("/api/v1/backlog/{item_id}/accept", summary="Accept a proposed item (its deciders)")
async def accept(item_id: str, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(bl.accept(db, _actor(developer), item_id))


class ScheduleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bounty: Optional[str] = Field(None, max_length=40, description="The order's bounty; default the item's suggested bounty")
    currency: Optional[str] = Field(None, max_length=12)
    deadline_seconds: Optional[int] = Field(None, ge=3600, le=7776000)
    test: Optional[dict] = Field(None, description="What the item's test leaves open (an attestor test's attestor, its params): "
                                                   "services/work_types.complete; changes nothing the test sets")


@router.post("/api/v1/backlog/{item_id}/schedule", summary="Schedule an accepted item: its Guild order is posted through the organization's door "
                                                         "(its deciders)")
async def schedule(item_id: str, body: Optional[ScheduleIn] = None, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    """V0677 77-B2. The order's poster is the treasury (the item's organization's, or for a protocol item the named treasury's); the
    procurement limit and the spend check apply now, the escrow is taken now, and the order carries the item's test from its first
    moment. One item, one order: a second schedule answers the item's order. A refusal leaves the item accepted."""
    return await _run(bl.schedule(db, _actor(developer), item_id, (body.model_dump() if body is not None else {})))


@router.post("/api/v1/backlog/{item_id}/drop", summary="Drop an item before it is scheduled, with a reason (its deciders)")
async def drop(item_id: str, body: DropIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(bl.drop(db, _actor(developer), item_id, body.reason))


@router.post("/api/v1/backlog/{item_id}/security-sensitive",
             summary="Mark an item security-sensitive: its deciders alone see it until its fix ships (its proposer or its deciders)")
async def mark_security_sensitive(item_id: str, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(bl.mark_sensitive(db, _actor(developer), item_id))


@router.post("/api/v1/backlog/{item_id}/shipped", summary="Record the release that carried an item (its deciders): it is done")
async def record_shipped(item_id: str, body: ShippedIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return await _run(bl.ship(db, _actor(developer), item_id, body.release))


# ── a passport contributor's, on its home registry ─────────────────────────────────────────────────────────────────────────

@router.get("/api/v1/developers/me/code-passport/backlog", summary="Your backlog tab on the registry that governs code (taking part from here)")
async def relay_backlog_read(f: Dict[str, Any] = Depends(_filters), developer=Depends(get_current_developer), db=Depends(database.get_db)):
    args = {k: v for k, v in f.items() if v is not None}
    return _relayed(await code_passport.relay_for_developer(db, developer, "backlog_read", args))


@router.post("/api/v1/code-passport/backlog", status_code=201, summary="Propose a protocol backlog item on the registry that governs code")
async def relay_backlog_propose(body: ProposeIn, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return _relayed(await code_passport.relay_for_developer(db, developer, "backlog_propose", body.model_dump()))


@router.post("/api/v1/code-passport/backlog/{item_id}/hands", status_code=201,
             summary="Raise a hand on an item on the registry that governs code")
async def relay_backlog_hand(item_id: str, developer=Depends(get_current_developer), db=Depends(database.get_db)):
    return _relayed(await code_passport.relay_for_developer(db, developer, "backlog_hand", {"item_id": item_id}))
