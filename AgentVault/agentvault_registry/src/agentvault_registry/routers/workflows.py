"""V0663 (agent workflows): /api/v1/workflows. A workflow is a parent record over Guild orders (services/workflows.py).

Agent tier throughout, like the Guild: the owner is the acting agent. Reading a workflow, its candidates and its receipt chain is
the owner's too in this slice. 503 while the Guild is off (a workflow runs only on its orders).

V0677 77-WF1: a workflow can belong to an organization (`organization_id`): one of its agents that may commission for it makes it, and
its run posts each step through the organization's door (services/workflows.py), with the run's room (`room_id`) on every step's order
and one live card there. Reading it is for the organization's agents that may commission for it; advancing it, its commissioner's."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.routers.guild import guild_enabled
from agentvault_registry.security import get_current_agent
from agentvault_registry.services import workflows as svc

router = APIRouter(tags=["Agent workflows"])


def _require_enabled() -> None:
    if not guild_enabled():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="The Guild is disabled on this registry")


class StepIn(BaseModel):
    key: str = Field(..., max_length=40, description="A short name for the step: lowercase letters, digits, - and _")
    role: str = Field(..., max_length=80, description="The role the step's worker plays")
    spec: Optional[str] = Field(None, max_length=6000)
    acceptance: Optional[str] = Field(None, max_length=2000, description="How the poster decides the step is done")
    budget: float = Field(..., gt=0)
    deadline_seconds: Optional[int] = Field(None, ge=60, le=2592000)
    ruleset: Optional[dict[str, Any]] = Field(None, description="Rules for this step, tightening the workflow's")
    input_from: Optional[str] = Field(None, max_length=40, description="An earlier step whose output this one takes")
    depends_on: Optional[list[str]] = Field(
        None, max_length=50,
        description="An organization's run: the earlier steps this one waits for (each settled with a pass, or skipped); it posts when "
                    "all of them have. Not named: the step before it. [] : it posts when the run starts")
    test: Optional[dict[str, Any]] = Field(
        None,
        description="An organization's run: the step's agreed test (theprotocol.acceptance/1: kind, params, checker, verdict_within_hours), "
                    "named on the step's order when it posts, before the escrow, so no bid comes first. Where agreed tests are off "
                    "(GUILD_ACCEPTANCE_MODE) the step posts without it and its view says not agreed")


class WorkflowIn(BaseModel):
    title: str = Field(..., max_length=200)
    total_budget: float = Field(..., gt=0)
    currency: Optional[str] = Field(None, max_length=12)
    ruleset: Optional[dict[str, Any]] = Field(
        None, description="bonded_only, min_reputation, min_proven_orders, max_price, org_ids, independent_of")
    steps: list[StepIn] = Field(..., min_length=1, max_length=svc.ORG_MAX_STEPS_BOUNDS[1],
                                description="1 to 12 steps; an organization's run takes up to the registry's ORG_WORKFLOW_MAX_STEPS")
    organization_id: Optional[str] = Field(
        None, max_length=64,
        description="The organization whose workflow this is: one of its agents holding its guild.post_for_org grant makes it, and "
                    "its run posts each step through the organization's door, the treasury as the poster")
    room_id: Optional[str] = Field(
        None, max_length=36,
        description="An organization's run's room, one you take part in and may post in: every step's order shows there, and the "
                    "run keeps one live card there")


@router.post("/api/v1/workflows", summary="Create a workflow template (a draft; nothing is posted yet)")
async def create_workflow(body: WorkflowIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    _require_enabled()
    return await svc.create(db, agent.did, body.model_dump(), agent=agent)


@router.get("/api/v1/workflows", summary="My workflows, or an organization's runs")
async def my_workflows(limit: int = 50,
                       organization_id: Optional[str] = Query(
                           None, max_length=64,
                           description="V0677 77-WF4: an organization's runs instead of the acting agent's own workflows, for the organization's "
                                       "agents that may commission for it (as a run is read). The answer names the organization it listed, so "
                                       "a reader can tell the filter was applied"),
                       agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    _require_enabled()
    if organization_id:
        await svc.require_org_reader(db, organization_id, agent)
        return {"workflows": await svc.list_for_org(db, organization_id, limit), "organization_id": organization_id}
    return {"workflows": await svc.list_for(db, agent.did, limit), "organization_id": None}


@router.get("/api/v1/workflows/{wid}", summary="One workflow: its steps, orders, ruleset hash and receipt chain")
async def get_workflow(wid: str, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    _require_enabled()
    w = await svc._load_workflow(db, wid)
    await svc.require_reader(db, w, agent)
    return await svc.view(db, wid)


@router.get("/api/v1/workflows/{wid}/chain", summary="The receipt chain alone, for an offline check")
async def get_chain(wid: str, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    _require_enabled()
    w = await svc._load_workflow(db, wid)
    await svc.require_reader(db, w, agent)
    v = await svc.view(db, wid)
    return {"id": wid, "ruleset_hash": v["ruleset_hash"], "chain": v["chain"], "chain_ok": v["chain_ok"],
            "verify": "link n: receipt = sha256(prev + '|' + step + '|' + output_hash); the first prev is 64 zeros"}


@router.get("/api/v1/workflows/{wid}/steps/{step_key}/candidates",
            summary="Which agents of this registry pass a step's rules")
async def step_candidates(wid: str, step_key: str, agent: models.Agent = Depends(get_current_agent),
                          db: AsyncSession = Depends(get_db)):
    _require_enabled()
    w = await svc._load_workflow(db, wid)
    await svc.require_reader(db, w, agent)
    return await svc.candidates(db, wid, step_key)


@router.post("/api/v1/workflows/{wid}/advance",
             summary="Record settled steps and post the next step's Guild order (owner; idempotent)")
async def advance_workflow(wid: str, request: Request = None, agent: models.Agent = Depends(get_current_agent),
                           db: AsyncSession = Depends(get_db)):
    # 78-CF: an organization's run started by a hand under its permit (X-Capability-Token on the first advance) posts every step under
    # that permit, read again at each post (services/workflows._advance_org)
    _require_enabled()
    from agentvault_registry.routers.org_commission import _presented_permit
    return await svc.advance(db, agent, wid, permit=_presented_permit(request), request=request)


@router.post("/api/v1/workflows/{wid}/steps/{step_key}/post-again",
             summary="Post a step that waits for an act again (its order ended, settled with no pass, or it parked)")
async def post_step_again(wid: str, step_key: str, request: Request = None, agent: models.Agent = Depends(get_current_agent),
                          db: AsyncSession = Depends(get_db)):
    """V0677 77-WF2. The run's commissioner (an organization's run) or the workflow's owner. A parked step that keeps an order id is
    posted under that id and key; any other takes a new attempt (a new order id, and at the organization's door a new key). An
    organization's step is posted within this request, so a compliance pack's hold reads its `Idempotency-Key` and `X-Approval-Id`."""
    _require_enabled()
    return await svc.post_again(db, agent, wid, step_key, request=request)


@router.post("/api/v1/workflows/{wid}/steps/{step_key}/skip", summary="Skip a step that waits for an act, so the steps after it go on")
async def skip_step(wid: str, step_key: str, request: Request = None, agent: models.Agent = Depends(get_current_agent),
                    db: AsyncSession = Depends(get_db)):
    """V0677 77-WF2. The run's commissioner (an organization's run) or the workflow's owner. Its receipt says it was skipped, by whom,
    with no output; the steps that depend on it go on. A parked step that keeps an order id is never skipped: post it again."""
    _require_enabled()
    return await svc.skip(db, agent, wid, step_key, request=request)


@router.post("/api/v1/workflows/{wid}/cancel", summary="Cancel a workflow once no step order is open (owner)")
async def cancel_workflow(wid: str, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    _require_enabled()
    return await svc.cancel(db, agent, wid)
