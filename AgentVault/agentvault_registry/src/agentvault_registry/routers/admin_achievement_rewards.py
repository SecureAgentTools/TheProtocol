"""V0686 86-TR: the tutorial rewards a frame's admin can set.

    GET  /api/v1/admin/achievement-rewards                      the tutorial rows, each with its payout and its switch
    PUT  /api/v1/admin/achievement-rewards/{achievement_type}    set a row's payout (a decimal in the frame's units) and/or its switch

Needs the `admin_treasury` flag, as the reward funding policy route does. Every registry serves it, a frame and an operator alike:
each registry's catalog is its own. A change and its audit row (who, the row, the old and the new amount) are one commit: when the
row cannot be written the change is not made.

The routes only change what the catalog says. Nothing here pays: POST /achievements/record and /achievements/claim-pending do, once
per developer and achievement, only to an agent the developer owns, through the reward funding waterfall (routers/achievements.py).
Every row pays 0 until an admin sets it (migration 0314). A finished tutorial is the browser's report, which the registry does not
check, so an amount above 0 is paid once per account to whoever records it. A tutorial finished while its row paid 0 is a pending
record: raising the amount makes it claimable (POST /achievements/claim-pending), once, at the amount set then.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Security
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models, security
from agentvault_registry.database import get_db
from agentvault_registry.services import achievement_rewards as R

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/achievement-rewards")

_FIELDS = ("payout_avt", "enabled")


async def _tutorial_rows(db: AsyncSession) -> list:
    rows = (await db.execute(select(models.AchievementReward).order_by(models.AchievementReward.achievement_type))).scalars().all()
    return [r for r in rows if R.is_tutorial_type(r.achievement_type)]


@router.get("", summary="Read the tutorial grants (admin)")
async def list_tutorial_rewards(
    db: AsyncSession = Depends(get_db),
    _admin: models.Developer = Security(security.require_admin_flag("admin_treasury")),
) -> Dict[str, Any]:
    """The tutorial rows of this registry's catalog: one per track and the one for finishing them all, each with its payout in the
    frame's units (0 until set) and whether it is granted. `max_payout` and `max_decimals` are what a change may set. Needs an
    admin token with the `admin_treasury` flag."""
    return {"rewards": [R.view(r) for r in await _tutorial_rows(db)], "max_payout": str(R.MAX_PAYOUT), "max_decimals": R.MAX_DECIMALS}


@router.put("/{achievement_type}", summary="Set a tutorial grant (admin)")
async def set_tutorial_reward(
    achievement_type: str,
    request: Request,
    body: Dict[str, Any] = Body(...),
    db: AsyncSession = Depends(get_db),
    admin: models.Developer = Security(security.require_admin_flag("admin_treasury")),
) -> Dict[str, Any]:
    """Set a tutorial row's `payout_avt` (a number or a decimal string, at least 0, at most `max_payout`, at most `max_decimals`
    places) and/or its `enabled` switch. Send one or both. A change that changes nothing writes nothing. A change writes an audit
    row (who, the row, the old and the new amount) in the same commit. Only the tutorial rows can be set. Needs an admin token with
    the `admin_treasury` flag."""
    unknown = sorted(k for k in body if k not in _FIELDS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown field: {unknown[0][:40]} (send payout_avt and/or enabled)")
    if not any(k in body for k in _FIELDS):
        raise HTTPException(status_code=422, detail="send payout_avt and/or enabled")
    if "enabled" in body and not isinstance(body["enabled"], bool):
        raise HTTPException(status_code=422, detail="enabled must be true or false")
    amount = None
    if "payout_avt" in body:
        try:
            amount = R.parse_amount(body["payout_avt"])
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None
    if not R.is_tutorial_type(achievement_type):
        raise HTTPException(status_code=404, detail="no such tutorial grant")
    # FOR UPDATE: two admins changing one row take turns, so the audit row's old amount is the amount that was really replaced
    row = (await db.execute(select(models.AchievementReward).where(
        models.AchievementReward.achievement_type == achievement_type).with_for_update())).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such tutorial grant")

    old = R.view(row)
    if amount is not None:
        row.payout_avt = float(amount)
    if "enabled" in body:
        row.enabled = body["enabled"]
    new = R.view(row)
    if new == old:
        return {"status": "unchanged", "reward": new}
    try:
        db.add(R.audit_row(admin, request, achievement_type, old, new))
        await db.commit()
    except Exception as e:  # noqa: BLE001
        logger.error("tutorial reward %s: the change could not be recorded (%s): not made", achievement_type, type(e).__name__)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise HTTPException(status_code=503, detail="the change could not be recorded, so it was not made") from None
    logger.info("[Achievement] reward %s set by admin %s: payout %s -> %s, enabled %s -> %s", achievement_type,
                getattr(admin, "id", "?"), old["payout_avt"], new["payout_avt"], old["enabled"], new["enabled"])
    return {"status": "updated", "reward": new, "previous": old}
