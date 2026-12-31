"""What waits for the signed-in person, in one read (91-IN, DESIGN_91IN section 2). It decides nothing and changes nothing."""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.security import get_current_developer
from agentvault_registry.services import waiting as svc

router = APIRouter(tags=["Waiting for you"])


@router.get("/api/v1/waiting", summary="Everything that waits for me, in one list")
async def what_waits(dev: models.Developer = Depends(get_current_developer), db: AsyncSession = Depends(get_db)):
    """One read over everything the signed-in person can decide: the agents they created and the organizations they own or
    administer. An API key may read it; it decides nothing. An agent reads its own inbox at `GET /api/v1/chat/inbox` instead.

    `items` come in the order to look at them (`group`: now, holds, rest, votes, know). `number` is how many wait for a decision
    (now, holds and rest; votes and work you do yourself are not counted) and is exact also when a kind lists only its first fifty
    (`more` names the rest). A kind that could not be read stands in `not_read`, and `number` is null only when none could be read."""
    return await svc.waiting(db, dev)
