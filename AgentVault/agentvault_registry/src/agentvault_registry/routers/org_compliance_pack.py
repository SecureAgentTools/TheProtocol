"""V0673 73-P8 (order gwo_841bc55bb8992cf5b34ad14e; design 2 amendment 2): the organization's members read what its compliance packs do.

  GET /api/v1/organizations/{org_id}/compliance-pack     every rule with its own and effective mode, the five outcomes counted by rule over 30 days, the holds

Members only (an owner, an admin, a member or a guest of THIS organization: a stranger is refused by the organization authority, 403 or 404 as every
organization route answers). Read-only: nothing is written. The data is P2's org_compliance_events and the packs the content-change rail applied; the view
and its rules are services/pack_rules (the one reader).
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.database import get_db
from agentvault_registry.security import get_current_actor_for_read_or_key
from agentvault_registry.services import org_actor, pack_rules

router = APIRouter(prefix="/api/v1/organizations", tags=["Organizations"])


def frame_mode() -> str:
    """The frame's switch for packs (off, shadow or enforce; anything else reads as off): the value registry-config states, from the function the rails read."""
    return pack_rules.cp.frame_mode()


@router.get("/{org_id}/compliance-pack", summary="What the organization's compliance packs do: each rule's mode, the counts, the holds (members only)")
async def get_compliance_pack(
    actor: Annotated[dict, Depends(get_current_actor_for_read_or_key)],
    org_id: str = Path(..., description="Organization ID"),
    db: AsyncSession = Depends(get_db),
):
    org, _who = await org_actor.org_authority(db, org_id, actor, "guest")
    return await pack_rules.compliance_view(db, org.id, org.settings or {})
