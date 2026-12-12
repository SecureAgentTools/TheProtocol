"""V0683 83-PB: the physical profile extension's reads (services/physical_agent_card.py).

    GET /api/v1/physical/profile-extension     the extension's URI, version and JSON Schema, and this frame's mode
    GET /api/v1/physical/agents/{agent_did}    one machine's profile as its card declares it, each value with its
                                               source; what this registry holds about its evidence key and anchors;
                                               whether it is available now (its state word and read time to its owner
                                               and to the parties to an agreement with it); its witnesses

Both routes answer only where the frame serves the extension (PHYSICAL_PROFILES_MODE shadow or on). Under off they answer
403 with the switch's sentence and are left out of the OpenAPI schema (main.py mounts this router with include_in_schema
from the mode). Reads only: nothing here writes.
"""
from __future__ import annotations

import logging
from typing import Annotated, Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import database, models
from agentvault_registry.core.physical_mode import physical_profiles_mode
from agentvault_registry.security import get_current_actor_for_read_optional
from agentvault_registry.services import physical_agent_card as _pac
from agentvault_registry.services.home_extensions import is_native

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/physical", tags=["Physical profiles"])


def require_physical_profiles_served() -> None:
    """403 with the switch's sentence where PHYSICAL_PROFILES_MODE is off (read per call)."""
    if not _pac.served():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_pac.OFF_SENTENCE)


@router.get(
    "/profile-extension",
    summary="The physical profile extension: URI, version and JSON Schema",
    description="The A2A agent card extension this registry checks physical profiles against, with its JSON Schema and "
                "this frame's PHYSICAL_PROFILES_MODE. Public.",
    dependencies=[Depends(require_physical_profiles_served)],
)
async def get_physical_profile_extension() -> Dict[str, Any]:
    return {
        "uri": _pac.EXTENSION_URI,
        "version": _pac.EXTENSION_VERSION,
        "spec": _pac.SPEC_NAME,
        "schema_sha256": _pac.SCHEMA_SHA256,
        "mode": physical_profiles_mode(),
        "placement": "top-level extensions[] of the agent card, one entry",
        "safety": _pac.SAFETY_LINE,
        "schema": _pac.schema(),
    }


async def _card_for(db: AsyncSession, did: str) -> Optional[models.AgentCard]:
    """The active card for the DID: this registry's own when it holds one, else the newest mirror."""
    rows = (await db.execute(
        select(models.AgentCard)
        .where(models.AgentCard.agent_did == did, models.AgentCard.is_active == True)  # noqa: E712
        .order_by(models.AgentCard.updated_at.desc())
        .limit(10)
    )).scalars().all()
    native = [r for r in rows if is_native(r.card_data)]
    return (native or list(rows) or [None])[0]


@router.get(
    "/agents/{agent_did}",
    summary="One machine's physical profile, as declared, with what this registry holds beside it",
    description="The physical profile the machine's card declares (every value shown as declared by its owner), this "
                "registry's check of the extension, what this registry holds about the machine's evidence key and its "
                "last anchor, whether the machine is available now, and its witnesses. The machine's state word and "
                "the time it was read are shown to its owner and to the parties to an agreement with it; anyone else "
                "reads only whether it is available. With optional=true, a DID with no profile to show answers 200 "
                "with profile \"none\" instead of 404. Public.",
    dependencies=[Depends(require_physical_profiles_served)],
)
async def get_agent_physical_profile(
    agent_did: str = Path(..., min_length=8, max_length=200, description="The machine agent's DID."),
    db: AsyncSession = Depends(database.get_db),
    viewer: Optional[dict] = Depends(get_current_actor_for_read_optional),
    optional: Annotated[bool, Query(description="Answer 200 with profile \"none\", not 404, when there is no card "
                                                "here or its card declares no physical profile.")] = False,
) -> Dict[str, Any]:
    card = await _card_for(db, agent_did)
    # 84-NT: a caller that only shows a notice (the pay page) asks whether there is a profile at all; "none" is its
    # ordinary answer, not a refusal
    if optional and (card is None or _pac.extension_from_card(card.card_data if isinstance(card.card_data, dict) else {}) is None):
        return {"agent_did": agent_did, "profile": "none"}
    if card is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"agent_card_not_found: no active agent card for {agent_did} on this registry.")
    cd = card.card_data if isinstance(card.card_data, dict) else {}
    ext = _pac.extension_from_card(cd)
    if ext is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"no_physical_profile: the card of {agent_did} carries no physical profile "
                                   "extension in its top-level extensions[].")
    params = ext.get("params") if isinstance(ext.get("params"), dict) else None
    local = is_native(cd)
    fm = cd.get("federation_metadata") if isinstance(cd.get("federation_metadata"), dict) else {}
    problems = _pac.check(cd)
    from agentvault_registry.services import acceptance_witness as _aw
    return {
        "agent_did": agent_did,
        "card_id": str(card.id),
        "name": card.name,
        "is_local": local,
        "origin": "Local" if local else (fm.get("origin_registry_name") or fm.get("source_registry") or "Federated"),
        "uri": _pac.EXTENSION_URI,
        "version": (params or {}).get("version"),
        "spec": _pac.SPEC_NAME,
        # this registry's reading of the spec: the extension's form, never the truth of a value
        "check": {"valid": not problems, "problems": problems, "mode": physical_profiles_mode()},
        "declared": _pac.declared(params),
        "evidence": await _pac.evidence(db, agent_did, params) if local else None,
        "machine": await _pac.machine_view(db, agent_did, viewer) if local else None,
        "witnessing": await _aw.summary_for_worker(db, agent_did) if local else None,
        "index": _pac.facets(params),
        "safety": _pac.SAFETY_LINE,
    }
