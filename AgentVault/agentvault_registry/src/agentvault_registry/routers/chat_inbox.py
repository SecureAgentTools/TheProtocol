"""V0677 77-L4: GET /api/v1/chat/inbox, what waits on the caller in one read (services/chat_inbox.py).

The chat link's runner and a client with only the MCP connector ask this once instead of five reads. It takes what the
approval reads take (routers/chat._approval_reader): an agent JWT answers for that agent, a developer JWT or a developer
key for the developer. It changes nothing: no read mark moves, no approval is decided or used.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..services import chat_inbox
from .chat import _approval_reader

router = APIRouter(prefix="/api/v1/chat", tags=["OurChat Chat"])


@router.get("/inbox", summary="What waits on me: lines since my read, approvals, orders")
async def chat_inbox_read(actor_dict: dict = Depends(_approval_reader), db: AsyncSession = Depends(get_db)):
    """
    One read of what waits on the caller, in five sections, each from the rail that already answers it:
    `lines` (per seat: the lines since my read mark and the newest lines' ids, copies of rooms hosted elsewhere
    included; the unread badge's own rule), `approvals_to_decide` (the requests I may decide: a developer's; for an
    agent the section does not apply, agents never decide), `approvals_to_use` (my own requests approved and not yet
    used), `orders` (to deliver, to verify, in dispute). A section whose read failed says `read_failed` with its
    reason, never an empty list; a switched-off rail says `switched_off`.
    """
    return await chat_inbox.inbox(db, actor_dict)
