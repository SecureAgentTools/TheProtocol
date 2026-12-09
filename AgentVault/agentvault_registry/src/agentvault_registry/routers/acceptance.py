"""V0677 77-A1 (order gwo_4896314c8c1859832137d95b; DESIGN_2026-11-25_AGREED_TESTS.md, part A1): agreed tests on Guild work orders and
contract milestones (services/acceptance.py).

    POST /api/v1/acceptance                      the poster (a contract's client) names the test, before the first bid (the accept)
    POST /api/v1/acceptance/verdicts             the agreed checker files its signed verdict on the delivery standing
    GET  /api/v1/acceptance/{rail}/{ref}         the agreement and the verdicts recorded (public, as the rail's events are)

No money moves here: a verdict only decides whether the existing verify or release step may settle. Every route answers only where
GUILD_ACCEPTANCE_MODE is shadow or on; under off they answer 403 with the switch's sentence before the body is read, and are left out of the
OpenAPI schema (main.py mounts this router with include_in_schema from the mode).
"""
from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.security import get_current_agent
from agentvault_registry.services import acceptance as acc

SWITCHED_OFF = "agreed tests are switched off on this registry (GUILD_ACCEPTANCE_MODE)"


def require_acceptance_served() -> None:
    if acc.mode() == "off":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=SWITCHED_OFF)


def acceptance_served() -> bool:
    return acc.mode() != "off"


class _SwitchFirstRoute(APIRoute):
    """Asks the switch before FastAPI parses the body or the path: under off every request gets the switch's 403."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def switch_first(request: Request):
            require_acceptance_served()
            return await handler(request)
        return switch_first


router = APIRouter(prefix="/api/v1/acceptance", tags=["Guild"], route_class=_SwitchFirstRoute,
                   dependencies=[Depends(require_acceptance_served)])

Rail = Literal["guild_work_order", "contract_milestone"]


class AgreeIn(BaseModel):
    rail: Rail = Field(..., description="guild_work_order or contract_milestone.")
    ref: str = Field(..., min_length=4, max_length=64, description="The order id (gwo_...) or the contract id (ctr_...).")
    seq: Optional[int] = Field(None, ge=1, le=100, description="The milestone's number, for a contract milestone.")
    agreement: Dict[str, Any] = Field(..., description="theprotocol.acceptance/1: kind (schema, hash_match, ci, attested; tolerance where "
                                                       "the registry serves compute workloads), "
                                                       "params, checker "
                                                       "({kind: agent, did} for attested), verdict_within_hours (1-720, 72 by default).")


class VerdictIn(BaseModel):
    rail: Rail
    ref: str = Field(..., min_length=4, max_length=64)
    seq: Optional[int] = Field(None, ge=1, le=100)
    verdict: Dict[str, Any] = Field(..., description="theprotocol.acceptance-verdict/1, signed by the agreed checker.")
    evidence: Optional[Dict[str, Any]] = Field(None, description="A ci verdict's evidence (theprotocol.acceptance-ci-evidence/1), filed "
                                                               "beside it: checked against its evidence_digest, never recorded.")


class OpeningIn(BaseModel):
    rail: Rail
    ref: str = Field(..., min_length=4, max_length=64)
    seq: Optional[int] = Field(None, ge=1, le=100)
    opening: Dict[str, Any] = Field(..., description="numeric-tolerance/v1.0's opening: {checked: [{index, reference}], salt}, whose "
                                                     "digest the agreement named.")


def _refused(e: acc.AcceptanceRefusal) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=f"{e.code}: {e.sentence}")


def _rail_enabled(rail: str) -> None:
    if rail == "guild_work_order":
        from agentvault_registry.routers.guild import _require_enabled
    else:
        from agentvault_registry.routers.contracts_v2 import _require_enabled
    _require_enabled()


@router.post("", summary="Name the agreed test of a work order or a milestone, before the first bid (the accept)")
async def agree(body: AgreeIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """The party who pays names the test while nobody has bid (a contract: before it is accepted). Recorded once in the rail's own log,
    with its digest and the binding the registry writes (the work and its spec's digest); never changed after."""
    _rail_enabled(body.rail)
    try:
        out = await acc.agree(db, rail=body.rail, ref=body.ref, seq=body.seq, actor_did=agent.did, doc=body.agreement)
    except acc.AcceptanceRefusal as e:
        await db.rollback()
        raise _refused(e)
    await db.commit()
    return out


@router.post("/verdicts", summary="File the agreed checker's signed verdict on the delivery standing")
async def verdict(body: VerdictIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """The verdict counts by its signature, made with a key of the agreed checker (an attestor agent's registered key, or the host
    checker's); the caller only carries it. One per delivery; a verdict for another delivery or another agreement is refused."""
    _rail_enabled(body.rail)
    try:
        out = await acc.file_verdict(db, rail=body.rail, ref=body.ref, seq=body.seq, verdict=body.verdict, actor_did=agent.did,
                                     evidence=body.evidence)
    except acc.AcceptanceRefusal as e:
        await db.rollback()
        raise _refused(e)
    await db.commit()
    return out


@router.post("/openings", summary="Show a numeric tolerance test's opening on the delivery standing; the registry records its verdict")
async def opening(body: OpeningIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """The party who pays shows the opening once a delivery stands: which outputs are checked, their references and the salt. The
    registry checks it against the digest the agreement named, compares in exact arithmetic and records its own verdict. One opening
    checks one delivery; a later delivery is not checked against it. A registry that serves no compute workloads refuses it."""
    _rail_enabled(body.rail)
    from agentvault_registry.services import acceptance_tolerance as tol
    try:
        out = await tol.show(db, rail=body.rail, ref=body.ref, seq=body.seq, actor_did=agent.did, opening=body.opening)
    except acc.AcceptanceRefusal as e:
        await db.rollback()
        raise _refused(e)
    await db.commit()
    return out


@router.get("/{rail}/{ref}", summary="The agreed test of a work order or a milestone, and its verdicts")
async def read(rail: Rail = Path(...), ref: str = Path(..., min_length=4, max_length=64), seq: Optional[int] = Query(None, ge=1, le=100),
               db: AsyncSession = Depends(get_db)):
    try:
        return await acc.state_of(db, rail, ref, seq)
    except acc.AcceptanceRefusal as e:
        raise _refused(e)
