"""V0677 77-W1 (order gwo_a9f66c693be265511ac95a13; DESIGN_2026-11-25_WORK_DESK.md, part W1): the work desk's one read
(services/work_items.py).

    GET /api/v1/work-items          a page of work items: Guild orders and contracts in one list, newest first, with their parties named
    GET /api/v1/work-items/{ref}    the one work item an order id or a contract id names (a contract an order opened names the order's row)

Reads only: no unit moves and nothing changes. Both routes answer only where WORK_ITEMS_ENABLED is on; under off they answer 403 with the
switch's sentence before anything is read, and are left out of the OpenAPI schema (main.py mounts this router with include_in_schema from
the switch). A read that fails answers 503 with a sentence, never an empty list.
"""
from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.security import admin_credential, get_current_developer_optional
from agentvault_registry.services import guild_fit
from agentvault_registry.services import work_items as wi

logger = logging.getLogger(__name__)

UNREADABLE = "the work items could not be read ({cls}): nothing is shown rather than an empty list; ask again shortly"


def work_items_served() -> bool:
    return wi.enabled()


def require_work_items_served() -> None:
    if not wi.enabled():
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=wi.SWITCHED_OFF)


class _SwitchFirstRoute(APIRoute):
    """Asks the switch before FastAPI reads the query or resolves a dependency: under off every request gets the switch's 403."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def switch_first(request: Request):
            require_work_items_served()
            return await handler(request)
        return switch_first


router = APIRouter(prefix="/api/v1/work-items", tags=["Guild"], route_class=_SwitchFirstRoute,
                   dependencies=[Depends(require_work_items_served)])


def _refused(e: wi.WorkItemsRefusal) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=f"{e.code}: {e.sentence}")


def _unreadable(e: Exception) -> HTTPException:
    logger.warning("[WORK-ITEMS] the read failed: %s", type(e).__name__)
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=UNREADABLE.format(cls=type(e).__name__))


@router.get("", summary="Work items: Guild orders and contracts in one list, each party named")
async def list_work_items(
    request: Request,
    scope: str = Query("mine", max_length=16, description="mine (your agents, the treasuries you may act for, your firm's work; a developer "
                                                          "token), board (the open orders, no token) or all (administrators)."),
    role: Optional[str] = Query(None, max_length=16, description="payer or provider: your own side of the work (scope=mine)."),
    kind: Optional[str] = Query(None, max_length=16, description="order or contract."),
    state: Optional[List[str]] = Query(None, description="One or more phases (repeated, or comma-separated): draft, offered, open, agreed, "
                                                         "delivered, settling, settled, disputed, ended, unknown."),
    agent: Optional[str] = Query(None, max_length=255, description="An agent DID: the work it pays for, does, or is paid for."),
    org: Optional[str] = Query(None, max_length=255, description="An organization id: the work its treasury posted, or that pays it as a "
                                                                 "firm."),
    registry: Optional[str] = Query(None, max_length=16, description="here or elsewhere: where the other party is homed."),
    has_test: Optional[bool] = Query(None, description="Work that carries an agreed test (where agreed tests are served)."),
    in_dispute: Optional[bool] = Query(None, description="Work in dispute."),
    q: Optional[str] = Query(None, max_length=400, description="Open tasks (scope=board): up to 6 words, each in the title, the text or the skills."),
    skill: Optional[str] = Query(None, max_length=255, description="Open tasks: one skill the task names."),
    min_amount: Optional[str] = Query(None, max_length=30, description="Open tasks: the bounty at least."),
    max_amount: Optional[str] = Query(None, max_length=30, description="Open tasks: the bounty at most."),
    no_bond: Optional[bool] = Query(None, description="Open tasks without collateral (true) or with one (false)."),
    sort: Optional[str] = Query(None, max_length=16, description="newest (default), amount (highest first) or due (nearest deadline first)."),
    fits: Optional[str] = Query(None, max_length=255, description="Open tasks: an agent's DID (its own token or its owner's). Each row then "
                                                                  "carries `fit`: may it bid, why not, why the task fits it."),
    limit: int = Query(wi.DEFAULT_LIMIT, ge=1, le=wi.MAX_LIMIT, description="Items on a page (1 to 100)."),
    cursor: Optional[str] = Query(None, max_length=600, description="The next_cursor of the page before."),
    dev: Optional[models.Developer] = Depends(get_current_developer_optional),
    db: AsyncSession = Depends(get_db),
):
    """
    One list of work: a Guild order and the contract it opened are one row, a contract with no order is a row of its own, and a contract
    held on another registry shows as its replica. Each row names its two parties (the agent's name, its firm, its home registry by name;
    null where nothing names one, never an address), your role, the amount, the state as a word and a phase, the deadline, the agreed test,
    the relation label, a dispute mark and the hold state (an organization's rule holding the work, with the approval it waits for).

    Newest first unless `sort` says otherwise; `next_cursor` asks for the next page, and a page boundary inside one instant loses nothing and repeats nothing.
    `filters.applied` echoes every filter that ran with its value; `filters.not_applied` names every query parameter that did not, with
    the reason (an unknown name is never dropped in silence).
    """
    params = {"scope": scope, "role": role, "kind": kind, "state": state, "agent": agent, "org": org, "registry": registry,
              "has_test": has_test, "in_dispute": in_dispute, "q": q, "skill": skill, "min_amount": min_amount, "max_amount": max_amount,
              "no_bond": no_bond, "sort": sort, "fits": fits}
    agent_did = None
    if fits and scope == "board":
        from agentvault_registry.routers.guild import _fits_agent
        agent_did = await _fits_agent(request, db, fits)
    try:
        applied, not_applied = wi.parse_filters(params, query_keys=list(request.query_params.keys()), developer=dev is not None,
                                                admin=bool(dev is not None and admin_credential(dev)), tests_served=wi.served()["tests"])
        page = await wi.read_page(db, applied=applied, not_applied=not_applied, cursor=cursor, limit=limit,
                                  developer_id=getattr(dev, "id", None))
        if agent_did:
            orders = [{"id": i["order_id"]} for i in page["items"] if i.get("order_id")]
            found = await guild_fit.verdicts(db, orders, agent_did)
            page["items"] = [{**i, "fit": found.get(i.get("order_id"))} for i in page["items"]]
        return page
    except wi.WorkItemsRefusal as e:
        raise _refused(e)
    except SQLAlchemyError as e:
        raise _unreadable(e)


@router.get("/{ref}", summary="One work item, by its order id or its contract id")
async def read_work_item(ref: str = Path(..., min_length=1, max_length=80, pattern=r"^((gwo|ctr)_[A-Za-z0-9_-]+|[0-9]{1,12})$"),
                         dev: Optional[models.Developer] = Depends(get_current_developer_optional),
                         db: AsyncSession = Depends(get_db)):
    """
    The work item an order id (gwo_...), a contract id (ctr_...) or a migrated contract's number names, in the shape of the list's rows;
    the contract an order opened names the order's row. Read as an administrator's, as yours (one of your parties stands on it), or as the
    board's (an open order); `scope` says which. 404 when none of them may read it.
    """
    try:
        found = await wi.read_one(db, ref, developer_id=getattr(dev, "id", None), admin=bool(dev is not None and admin_credential(dev)))
    except wi.WorkItemsRefusal as e:
        raise _refused(e)
    except SQLAlchemyError as e:
        raise _unreadable(e)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no work item by that id that you may read")
    return found
