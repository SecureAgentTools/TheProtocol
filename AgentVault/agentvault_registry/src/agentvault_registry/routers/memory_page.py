"""V0692 92-M4: what the owner's page of the memory reads (services/memory_page.py). The owner signed in only, never a key or an
agent; the acts are the calls of routers/memory.py. Everything answers 409 memory_off while MEMORY_MODE is off.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..services import memory_page as mp, memory_store as ms
from ..services.memory_rights import Who
from .memory import TakeBackIn, _lane, owner_of

router = APIRouter(prefix="/api/v1/memory/page", tags=["Memory"])


@router.get("", summary="The lanes, what stands in them, who may use them, the limits and who says yes")
async def overview(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await mp.overview(db, owner.account)


@router.get("/lanes/{lane_id}", summary="One lane with its entries, names, stranger's lines and the last look of an administrator")
async def lane(lane_id: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await mp.lane_view(db, owner.account, await _lane(db, owner, lane_id))


@router.get("/entries/{entry_id}", summary="One entry with all its versions")
async def entry(entry_id: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    got = await mp.entry_view(db, owner.account, ms.eid(entry_id))
    if got is None:
        raise ms.no(404, "no_entry", "There is no such entry.")
    return got


@router.get("/waiting", summary="What waits for a yes, with its reason and why the named agent may not answer")
async def waiting(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return {"waiting": await mp.waiting_view(db, owner.account)}


@router.get("/waiting/{entry_id}", summary="One proposal that waits for a yes, old and new side by side")
async def proposal(entry_id: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    found = await mp.waiting_view(db, owner.account, only=ms.eid(entry_id))
    if not found:
        raise ms.no(404, "not_waiting", "This proposal does not wait any more.")
    return found[0]


@router.get("/confirmed", summary="What an agent said yes to and what stands")
async def confirmed(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await mp.confirmed(db, owner.account)


@router.get("/unopened", summary="The decisions and lessons no session opened for the longest time")
async def unopened(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await mp.unopened(db, owner.account)


@router.get("/looks", summary="Every look an administrator of the network took, with the name")
async def looks(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await mp.looks(db, owner.account)


@router.post("/take-back/try", summary="What a take-back would do; nothing is changed")
async def try_take_back(body: TakeBackIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await mp.take_back_try(db, owner, since=body.since, author=body.author, confirmed_by=body.confirmed_by)
