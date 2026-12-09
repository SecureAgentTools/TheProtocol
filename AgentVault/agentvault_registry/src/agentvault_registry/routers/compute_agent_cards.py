"""V0683 83-PB: the compute workload extension's reads (services/compute_agent_card.py).

    GET /api/v1/compute/workload-extension     the extension's URI, version and JSON Schema, and this frame's mode
    GET /api/v1/compute/agents/{agent_did}     one agent's compute workload as its card declares it, each value with
                                               its source and each backend with its stated time, and this registry's
                                               check of the extension's form

Both routes answer only where the frame serves the extension (COMPUTE_WORKLOADS_MODE shadow or on). Under off they answer
403 with the switch's sentence and are left out of the OpenAPI schema (main.py mounts this router with include_in_schema
from the mode). Reads only: nothing here writes.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import database, models
from agentvault_registry.core.compute_mode import compute_workloads_mode
from agentvault_registry.services import compute_agent_card as _cac
from agentvault_registry.services.home_extensions import is_native

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/compute", tags=["Compute workloads"])


def require_compute_workloads_served() -> None:
    """403 with the switch's sentence where COMPUTE_WORKLOADS_MODE is off (read per call)."""
    if not _cac.served():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_cac.OFF_SENTENCE)


@router.get(
    "/workload-extension",
    summary="The compute workload extension: URI, version and JSON Schema",
    description="The A2A agent card extension this registry checks compute workloads against, with its JSON Schema and "
                "this frame's COMPUTE_WORKLOADS_MODE. Public.",
    dependencies=[Depends(require_compute_workloads_served)],
)
async def get_compute_workload_extension() -> Dict[str, Any]:
    return {
        "uri": _cac.EXTENSION_URI,
        "version": _cac.EXTENSION_VERSION,
        "schema_sha256": _cac.SCHEMA_SHA256,
        "mode": compute_workloads_mode(),
        "placement": "top-level extensions[] of the agent card, one entry",
        "schema": _cac._schema(),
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
    summary="One agent's compute workload, as declared, with this registry's check of its form",
    description="The compute workload extension the agent's card declares: its roles, backends (each with the time "
                "the card states for it), model, number format, metering and pricing, every value shown as declared by "
                "its owner; energy and latency as claims unless a meter or a measuring party stands behind them; and "
                "this registry's check of the extension against its spec. Public.",
    dependencies=[Depends(require_compute_workloads_served)],
)
async def get_agent_compute_workload(
    agent_did: str = Path(..., min_length=8, max_length=200, description="The agent's DID."),
    db: AsyncSession = Depends(database.get_db),
) -> Dict[str, Any]:
    card = await _card_for(db, agent_did)
    if card is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"agent_card_not_found: no active agent card for {agent_did} on this registry.")
    cd = card.card_data if isinstance(card.card_data, dict) else {}
    ext = _cac.extension_from_card(cd)
    if ext is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"no_compute_workload: the card of {agent_did} carries no compute workload "
                                   "extension in its top-level extensions[].")
    params = ext.get("params") if isinstance(ext.get("params"), dict) else None
    local = is_native(cd)
    fm = cd.get("federation_metadata") if isinstance(cd.get("federation_metadata"), dict) else {}
    problems = _cac.check(cd)
    return {
        "agent_did": agent_did,
        "card_id": str(card.id),
        "name": card.name,
        "is_local": local,
        "origin": "Local" if local else (fm.get("origin_registry_name") or fm.get("source_registry") or "Federated"),
        "uri": _cac.EXTENSION_URI,
        "version": (params or {}).get("version"),
        # this registry's reading of the spec: the extension's form, never the truth of a value
        "check": {"valid": not problems, "problems": problems, "mode": compute_workloads_mode()},
        "declared": _cac.declared(params),
        "index": _cac.facets(params),
    }
