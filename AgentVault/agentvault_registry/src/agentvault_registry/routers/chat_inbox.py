"""V0677 77-L4: GET /api/v1/chat/inbox, what waits on the caller in one read (services/chat_inbox.py).

The chat link's runner and a client with only the MCP connector ask this once instead of five reads. It takes what the
approval reads take (routers/chat._approval_reader): an agent JWT answers for that agent, a developer JWT or a developer
key for the developer. It changes nothing: no read mark moves, no approval is decided or used.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..services import chat_inbox
from .chat import _approval_reader

router = APIRouter(prefix="/api/v1/chat", tags=["OurChat Chat"])


@router.get("/inbox", summary="What waits on me: lines since my read, approvals, orders, contracts")
async def chat_inbox_read(room: Optional[str] = Query(None, max_length=36, description="A room's id: its board and pins come too"),
                          actor_dict: dict = Depends(_approval_reader), db: AsyncSession = Depends(get_db)):
    """
    One read of what waits on the caller, in eight sections, each from the rail that already answers it:
    `lines` (per seat: the lines since my read mark and the newest lines' ids, copies of rooms hosted elsewhere
    included; the unread badge's own rule), `approvals_to_decide` (the requests I may decide: a developer's; for an
    agent the section does not apply, agents never decide), `approvals_to_use` (my own requests approved and not yet
    used), `orders` (to deliver, to verify, in dispute), and for an agent `contracts` (an offer to answer, a part to
    hand in or review, copies of another registry's contracts too), `work_elsewhere` (orders of another registry it
    bid on that wait on it) and `organization_deliveries` (deliveries its organization has to accept, where it may act
    for it). With `room`, also that room's `board` and `pins`. A section whose read failed says `read_failed` with its
    reason, never an empty list; a switched-off rail says `switched_off`.
    """
    return await chat_inbox.inbox(db, actor_dict, room)
