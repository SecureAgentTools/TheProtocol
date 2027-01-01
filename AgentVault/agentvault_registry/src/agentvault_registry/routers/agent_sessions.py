"""V0692 92-SP2: the form of an owner's sessions (the agent sends it for itself) and the owner's read of them.

The form holds numbers and fixed words only: no text of a session, no path, no title, no name of a model. A field or a word
that is not named here is refused. Behaviour and the clearing: services/agent_sessions.py."""
from __future__ import annotations

import logging
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Security
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy.ext.asyncio import AsyncSession
from typing_extensions import Annotated

from .. import models
from ..database import get_db
from ..security import came_by_api_key, get_current_agent, get_current_developer
from ..services import agent_sessions

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/agents", tags=["Agent sessions"])

Count = Annotated[StrictInt, Field(ge=0, le=10 ** 15)]
Weighed = Annotated[float, Field(strict=True, ge=0, le=1e18, allow_inf_nan=False)]
Four = Annotated[List[Count], Field(min_length=4, max_length=4)]
FourWeighed = Annotated[List[Weighed], Field(min_length=4, max_length=4)]
Who = Annotated[str, Field(max_length=255, pattern=r"^(owner|order|other|did:[A-Za-z0-9._:%-]+)$")]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CallIn(_In):
    n: Annotated[StrictInt, Field(ge=1, le=10 ** 15)]
    at: AwareDatetime
    by: Who


class WindowIn(_In):
    percent: Annotated[float, Field(strict=True, ge=0, le=1000, allow_inf_nan=False)]
    resets: Optional[AwareDatetime] = None


class WindowsIn(_In):
    week: Optional[WindowIn] = None
    five_hours: Optional[WindowIn] = None


class KeeperIn(_In):
    next: Annotated[StrictInt, Field(ge=10, le=3600, description="Seconds until the next form.")]
    windows: WindowsIn = Field(default_factory=WindowsIn)
    measured: Optional[AwareDatetime] = None
    exact: StrictBool = False
    stop: Optional[Annotated[StrictInt, Field(ge=1, le=100)]] = Field(None, description="The percent of the mark.")
    ended: StrictBool = False


class SessionFormIn(_In):
    state: Literal["opening", "works", "idle", "waits", "closing", "closed"]
    since: AwareDatetime
    opened: Optional[AwareDatetime] = None
    hand: StrictBool = False
    by: Optional[Who] = None
    held: Optional[Literal["places", "agent", "folder", "window", "hours", "starts", "rings", "usage", "unread"]] = None
    memory: Optional[Count] = None
    mark: Optional[Count] = None
    helpers: Annotated[List[Count], Field(min_length=2, max_length=2, description="[at work, all]")] = Field(default_factory=lambda: [0, 0])
    used: Optional[Four] = Field(None, description="[new, written, read again, answers], counted up since `opened`.")
    weighed: Optional[FourWeighed] = None
    helpers_used: Optional[Four] = None
    helpers_weighed: Optional[FourWeighed] = None
    calls: Annotated[List[CallIn], Field(max_length=50)] = Field(default_factory=list)
    keeper: KeeperIn


class TakenOut(BaseModel):
    last_call: Optional[int] = Field(None, description="The number of the last call kept: send the calls above it.")
    late: bool = Field(..., description="A newer form was kept already: this one changed no last word and no sum.")


async def _push(owner: int, message: dict) -> None:
    try:
        from .websocket import manager
        await manager.broadcast_to_subscribers(f"chat:dev:{owner}", message)
    except Exception as e:  # noqa: BLE001 — the page reads again after a lost connection
        logger.debug("[SESSIONS] push to developer %s failed: %s", owner, e)


@router.put("/me/sessions/{role}", response_model=TakenOut, summary="Report what this agent's session of one role is at")
async def report(body: SessionFormIn, role: str = Path(..., pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$"),
                 agent: models.Agent = Security(get_current_agent), db: AsyncSession = Depends(get_db)):
    """An agent speaks for itself only. At most 10 roles an agent, 50 an account and 10 forms a minute for each role;
    everything is kept for 24 hours and read by the agent's owner alone."""
    owner = int(agent.creator_developer_id)
    answer, message = await agent_sessions.take(db, agent.did, owner, role, body.model_dump(mode="json"))
    await db.commit()
    if message is not None:
        await _push(owner, message)
    return answer


@router.get("/mine/sessions", summary="What your agents' sessions are at, with the last 24 hours")
async def mine(developer: models.Developer = Security(get_current_developer), db: AsyncSession = Depends(get_db)):
    """For the owner signed in, in the console or in Pocket: never with an API key, which an agent may hold."""
    if came_by_api_key():
        raise HTTPException(403, detail={"error": "sign_in", "message": "Sessions are read signed in: never with an API key."})
    return await agent_sessions.for_owner(db, int(developer.id))
