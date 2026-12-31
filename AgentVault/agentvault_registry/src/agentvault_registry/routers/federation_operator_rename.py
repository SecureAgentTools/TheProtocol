"""Cross-frame operator-rename apply endpoint (§2026-06-14).

The event-sourced operator IDENTITY rename's peer-side receiver. When an op is
re-slugged on its home frame, `reactor_operator_renamed` fans the change out to
each ACTIVE peer frame by POSTing here (Mode-2 federation auth, same pattern as
the blocklist proxy `federation_blocklist.py`). Each peer applies the rename to
ITS OWN local derived rows (peer_registries + agent_cards origin) via
`apply_operator_rename_local` — never reaching across to another frame's DB.

Idempotent (replays are no-ops once the rows are at the new slug). This is how
the rename converges B/C without direct cross-frame SQL — the audit lives in the
`OperatorRenamed` event on the home frame + this endpoint's logs.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models
from ..core.federation_auth import require_peer_registry_identity
from ..database import get_db
from ..services import agent_home as _home
from ..services.agent_home_routes import asks_agent_home
from ..services.operator_rename_apply import apply_operator_rename_local
from ..services.peer_identity import answers_to_name

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/federation/admin/operators",
    tags=["Federation Operator Rename"],
)


class OperatorRenameApplyBody(BaseModel):
    old_slug: str = Field(..., min_length=1, max_length=64)
    new_slug: str = Field(..., min_length=1, max_length=64)
    new_base_url: Optional[str] = Field(None, max_length=300)
    new_operator_did: Optional[str] = Field(None, max_length=255)
    actor: str = Field("home_frame_reactor", max_length=200)


def _answers_either_way(row, name: str) -> bool:
    """Does `row` answer to `name` in any spelling, with or without the prefix `registry-` that the payment path puts before it?"""
    bare = name[len("registry-"):] if name.lower().startswith("registry-") else name
    return answers_to_name(row, bare) or answers_to_name(row, f"registry-{bare}")


async def _refuse_a_rename_onto_another_row(db: AsyncSession, old_row, body: "OperatorRenameApplyBody") -> None:
    """V0688 88-WA: a rename moves a row to a new name and rewrites the origin of every card that named the old one. The new name or DID may not be
    another registry's: a row of the same trust domain that is only a card-fan-out ghost (`discovered`) may be collapsed into the renamed one (the
    dedup the rename was built with); a frame, a partner, an operator of another trust domain, or a row carrying the new DID is never taken over."""
    if "/" in body.old_slug or "/" in body.new_slug:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="A rename names registries by their plain names, never by an identity or an address.")
    new_row = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == body.new_slug))).scalar_one_or_none()
    rows = (await db.execute(select(models.PeerRegistry))).scalars().all()
    if old_row is None:     # V0689 89-AH: the cards under the old name are rewritten, so no registry but the renamed one may answer to it
        if any(_answers_either_way(r, body.old_slug) for r in rows if new_row is None or r.id != new_row.id):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="The old name is another registry's name here, so nothing is rewritten under it.")
    # an idempotent replay: no row carries the old name any more, the row that carries the new name is the one that was renamed (the caller was
    # already asked whether it speaks for that row)
    subject = old_row if old_row is not None else new_row
    for other in rows:     # V0691 90-SM: every row, in every spelling of the new name, not the exact name alone
        if (subject is not None and other.id == subject.id) or not _answers_either_way(other, body.new_slug):
            continue
        same_family = subject is not None and _home.row_trust_domain(other) == _home.row_trust_domain(subject)
        if not (same_family and str(getattr(other, "peer_type", "")).lower() == "discovered"):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="The new name is another registry's name here, so no row is renamed onto it.")
    if body.new_operator_did and hasattr(models.PeerRegistry, "operator_did"):
        other = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.operator_did == body.new_operator_did))).scalars().all()
        mine = {getattr(r, "id", None) for r in (old_row, new_row) if r is not None}
        if any(r.id not in mine for r in other):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="The new operator DID is another registry's here, so no row is renamed onto it.")


@router.post("/rename", include_in_schema=False)
@asks_agent_home("old_slug", "new_slug", "new_operator_did")
async def federation_apply_operator_rename(
    body: OperatorRenameApplyBody,
    federation_identity: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Apply an operator rename to THIS frame's local rows on behalf of the
    op's home frame. Mode-2 federation auth required. Idempotent.

    V0688 88-WA: the caller must be the registry that is renamed or the frame of its trust domain (the rule of the purge route), never any
    other identity, and the new name is never another registry's."""
    old_row = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == body.old_slug))).scalar_one_or_none()
    named = old_row
    if named is None:   # an idempotent replay: the row already carries the new name
        named = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == body.new_slug))).scalar_one_or_none()
    await _home.require_registry(db, federation_identity, named if named is not None else body.old_slug, route="operator-rename")
    await _refuse_a_rename_onto_another_row(db, old_row, body)
    logger.info(
        "[FedOpRename] apply from %s : %s → %s",
        federation_identity[:80], body.old_slug, body.new_slug,
    )
    result = await apply_operator_rename_local(
        db,
        old_slug=body.old_slug,
        new_slug=body.new_slug,
        new_base_url=body.new_base_url,
        new_operator_did=body.new_operator_did,
        actor=f"federation:{federation_identity[:60]}|{body.actor}",
    )
    return {"status": "applied", "federation_identity": federation_identity, **result}
