"""V0685 85-LA2: the landing page's pins, set by the frame's admin (services/landing_selection.py).

    GET /api/v1/admin/landing-pins    the pins, in the order the landing shows them
    PUT /api/v1/admin/landing-pins    {"pins": [agent DID, ...]}: up to six, in the order they show; [] clears them

The landing shows the pins first and fills the rest of its six by the rule (services/landing_selection.py); a pin whose
agent the public cannot see is left out there. Gated on admin_platform; a change writes an admin audit row. Nothing
here moves a unit.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Security
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models, security
from agentvault_registry.core.client_ip import effective_client_ip
from agentvault_registry.database import get_db
from agentvault_registry.services import landing_selection as ls
from agentvault_registry.services.admin_audit import log_admin_action

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/landing-pins", tags=["Admin - Landing"])


def _answer(pins: List[str]) -> Dict[str, Any]:
    return {"pins": list(pins), "size": ls.SIZE}


@router.get("")
async def get_landing_pins(
    db: AsyncSession = Depends(get_db),
    admin: models.Developer = Security(security.require_admin_flag("admin_platform")),
):
    return _answer(await ls.get_pins(db))


@router.put("")
async def put_landing_pins(
    request: Request,
    body: Dict[str, Any] = Body(..., description='{"pins": [agent DID, ...]}: up to six, in the order they show; [] clears them'),
    db: AsyncSession = Depends(get_db),
    admin: models.Developer = Security(security.require_admin_flag("admin_platform")),
):
    pins, problems = ls.clean_pins((body or {}).get("pins") if isinstance(body, dict) else None)
    if problems:
        raise HTTPException(status_code=422, detail={"message": "invalid landing pins", "errors": problems})
    stored = await ls.set_pins(db, pins)
    await log_admin_action(
        db,
        action="landing.pins_set",
        actor_id=str(getattr(admin, "id", "")),
        actor_ip=effective_client_ip(request),
        target_type="landing_pins",
        details={"pins": stored},
    )
    logger.info("[LANDING] pins set (%d) by dev=%s", len(stored), getattr(admin, "id", "?"))
    return _answer(stored)
