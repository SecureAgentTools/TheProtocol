"""V0677 77-A10 (order gwo_ff6b2a3a229c1d58f275021f; DESIGN_2026-11-25_AGREED_TESTS.md, part A10): work types (services/work_types.py).

    GET  /api/v1/guild/work-types              the four starter work types: each one's form, test, what the poster names, and whether it
                                               posts here today (a kind not open yet names the part that opens it)
    POST /api/v1/guild/orders/from-template    post a Guild order from a work type in one press: a starter, or a library template's
                                               published version; the order carries the work type's test and keeps its version

Both answer only where GUILD_ACCEPTANCE_MODE is shadow or on: under off they answer 403 with the switch's sentence before the body is read,
and are left out of the OpenAPI schema (main.py mounts this router with include_in_schema from the switch, as routers/acceptance.py). The
post escrows the bounty exactly as POST /api/v1/guild/orders does (routers/guild._post_order); nothing else moves a unit.
"""
from __future__ import annotations

from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.routers.acceptance import _SwitchFirstRoute, require_acceptance_served
from agentvault_registry.security import get_current_agent, read_presented_permit
from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import work_types as wt

router = APIRouter(prefix="/api/v1/guild", tags=["The Guild"], route_class=_SwitchFirstRoute,
                   dependencies=[Depends(require_acceptance_served)])


class FromTemplateIn(BaseModel):
    work_type: Optional[str] = Field(None, max_length=64, description="A starter work type: code-ci, document-review, data-file-schema or "
                                                                      "proof-run (GET /api/v1/guild/work-types).")
    template_id: Optional[str] = Field(None, max_length=44, description="Or a library template (ctpl_...): its published version is posted. "
                                                                        "A public one that is not sold, or your own: an order is public, "
                                                                        "so a template whose terms are kept to its buyers, its "
                                                                        "organization or its id's holders is refused.")
    version: Optional[int] = Field(None, ge=1, description="The template's published version; default its current one.")
    title: Optional[str] = Field(None, max_length=200, description="The order's title; default the work type's.")
    spec: Optional[str] = Field(None, max_length=8000, description="What to do, in words; the form's answers are written under it.")
    terms: Optional[Dict[str, Any]] = Field(None, description="The form's answers, checked against the work type's form.")
    bounty: Optional[float] = Field(None, gt=0, description="The bounty; default the work type's suggested one.")
    currency: Optional[str] = Field(None, max_length=12)
    required_skills: Optional[List[str]] = None
    min_reputation: Optional[float] = None
    deadline_seconds: Optional[int] = Field(None, ge=60, le=2592000, description="The work deadline; default the work type's suggested one.")
    stake_required: Optional[float] = Field(None, ge=0, description="Collateral each bidder must lock.")
    intended_worker_did: Optional[str] = Field(None, max_length=120, description="The agent the task is meant for (a flag, never a gate).")
    award_to_intended: bool = Field(False, description="The named worker's bid at or under the bounty is awarded at once (needs "
                                                     "intended_worker_did).")
    room_id: Optional[str] = Field(None, max_length=36, description="A conversation your agent takes part in and may post in.")
    test: Optional[Dict[str, Any]] = Field(None, description="What the work type's test leaves open: its checker (an attestor test's "
                                                             "{kind: agent, did}), parameters it does not set, verdict_within_hours when it "
                                                             "sets none. Never what it sets.")


def _refused(e: wt.WorkTypeRefusal) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=f"{e.code}: {e.sentence}")


@router.get("/work-types", summary="The starter work types, each with its form, its test and whether it posts here today")
async def list_work_types():
    """The four starter work types every registry ships: code checked by CI, a document reviewed by an independent agent, a data file
    checked against a schema, a proof run checked by an independent agent. Each names its form, its test, what the poster names when it
    posts (the attestor, the parameters) and its suggested deadline; one whose kind is not open on this registry yet says so and names the
    part that opens it. A library template that carries a test is a work type too (GET /api/v1/contracts/templates)."""
    from agentvault_registry.routers.guild import _require_enabled
    _require_enabled()
    return {"mode": acc.mode(), "kinds_open": list(acc.kinds_open()), "work_types": wt.listing()}


@router.post("/orders/from-template", summary="Post a Guild order from a work type in one press: its form, bounty, deadline and test")
async def post_from_template(body: FromTemplateIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db),
                             request: Request = None,
                             idempotency_key: Annotated[Optional[str], Header(alias="Idempotency-Key")] = None,
                             response: Response = None):
    """
    Post an open Guild order from a work type: a starter (`work_type`) or a library template's published version (`template_id`,
    `version`). The order takes the work type's title, your answers to its form (written under your spec), its suggested bounty and work
    deadline unless you name your own, and its test, which you complete where it leaves something open (an attestor test's reviewer, its
    parameters): you change nothing the test sets. The test is the order's from its first moment, before anyone can bid, and never changes;
    the order keeps the version it came from. A work type whose kind is not open on this registry yet is refused, naming the part that opens
    it, and so is a library template whose terms are not public (sold, an organization's, unlisted) unless it is your own: the order is
    public and would publish them. The bounty is escrowed as for any order. With an `Idempotency-Key` header the post is safe to
    send again: the same key with the same body answers the same order.

    \f
    V0677 77-A10: services/work_types.source_for, compose_terms, complete and render_spec, then routers/guild._post_order with the test
    (recorded before the escrow) and the provenance (the posted event's `template`, guild_work_orders.template_version_id).
    """
    await read_presented_permit(db, request, agent.did, "contracts.engage")   # 89-LH: a presented permit is read, never ignored
    from agentvault_registry.routers import guild as _guild
    doc_of = body.model_dump(mode="json", exclude_none=True) if idempotency_key else {}
    if not doc_of.get("award_to_intended"):         # 90-GP: a body without the flag hashes as one sent before it existed
        doc_of.pop("award_to_intended", None)
    return await _guild.post_keyed(db, agent.did, idempotency_key, doc_of, response,
                                   lambda oid: _post_work_type(body, agent, db, request, oid))


async def _post_work_type(body: FromTemplateIn, agent: models.Agent, db: AsyncSession, request: Optional[Request], oid: Optional[str]):
    """The work type's order, made and posted (`oid`: the id a keyed post has, routers/guild.post_keyed)."""
    from agentvault_registry.routers import guild as _guild
    _guild._require_enabled()
    try:
        src = await wt.source_for(db, agent.did, work_type=body.work_type, template_id=body.template_id, version=body.version)
        block = src.get("acceptance")
        why = wt.closed_kind(block.get("kind")) if isinstance(block, dict) else None
        if why:
            raise wt.WorkTypeRefusal(409, "work_type_not_open", why)
        terms = wt.compose_terms(src, body.terms)
        doc = wt.complete(block, body.test)
        bounty = body.bounty if body.bounty is not None else src.get("suggested_amount")
        if bounty is None:
            raise wt.WorkTypeRefusal(422, "bounty", "this work type suggests no bounty: name one")
        spec = wt.render_spec(body.spec, src, terms)
    except wt.WorkTypeRefusal as e:
        await db.rollback()
        raise _refused(e) from None
    try:
        order = _guild.OrderPostIn(title=(body.title or src["title"])[:200], spec=spec, bounty=float(bounty), currency=body.currency,
                                   required_skills=body.required_skills, min_reputation=body.min_reputation,
                                   deadline_seconds=body.deadline_seconds or src.get("suggested_deadline_seconds"),
                                   stake_required=body.stake_required, intended_worker_did=body.intended_worker_did, room_id=body.room_id,
                                   award_to_intended=body.award_to_intended)
    except ValidationError as e:
        await db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="the order this work type makes is not one the Guild takes: " + "; ".join(
            f"{'.'.join(str(p) for p in x.get('loc', ()))}: {x.get('msg')}" for x in e.errors())) from None
    return await _guild._post_order(order, agent, db, order_id=oid, acceptance=doc, template=wt.provenance(src, terms), request=request,
                                    at_door=True)
