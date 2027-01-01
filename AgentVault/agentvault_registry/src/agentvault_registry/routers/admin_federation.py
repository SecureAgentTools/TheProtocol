"""API endpoints for federated peer registry management (admin-facing)."""
from typing import List, Optional
import math
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status, Security
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from .. import schemas, models
from ..database import get_db
from .. import security
from ..crud import crud_peer_registry
from ..services import act_words

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/federation/peers", tags=["Admin — Federation Peers"])
partners_router = APIRouter(prefix="/admin/federation", tags=["Admin — Federation Peers"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _notify_peer(peer, template: str, subject: str, extra_ctx: dict) -> None:
    """Best-effort email to a peer registry's admin contact. Never raises —
    a mail failure must not block the federation state change."""
    contact = getattr(peer, "admin_contact_email", None)
    if not contact:
        return
    try:
        from ..email_utils import send_themed_email
        ctx = {
            "peer_name": getattr(peer, "name", None),
            "peer_base_url": getattr(peer, "base_url", None),
            **extra_ctx,
        }
        await send_themed_email(
            subject=subject, recipients=[contact], template=template,
            context=ctx, theme="neural",
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("[Federation] peer notification email failed (%s): %s", template, e)


@router.get("/pending", response_model=schemas.PeerRegistryListResponse)
async def list_pending_peer_registries(
    skip: int = Query(0, ge=0, description="Number of items to skip"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum number of items to return"),
    db: AsyncSession = Depends(get_db),
    current_admin: models.Developer = Security(security.require_admin_flag("admin_federation"))
) -> schemas.PeerRegistryListResponse:
    """List all peer registries pending approval.
    
    Returns only peer registries with status='PENDING_APPROVAL'.
    
    Requires: Admin Developer JWT authentication
    """
    # Get pending peer registries
    peer_registries = await crud_peer_registry.get_peer_registries_by_status(
        db, "PENDING_APPROVAL", skip=skip, limit=limit
    )
    
    # Get total count for pagination
    total_count = await crud_peer_registry.count_peer_registries_by_status(db, "PENDING_APPROVAL")
    
    # Calculate pagination info
    total_pages = math.ceil(total_count / limit) if limit > 0 else 1
    current_page = (skip // limit) + 1 if limit > 0 else 1
    
    return schemas.PeerRegistryListResponse(
        items=[schemas.PeerRegistryRead.model_validate(pr) for pr in peer_registries],
        pagination=schemas.PaginationInfo(
            total_items=total_count,
            limit=limit,
            offset=skip,
            total_pages=total_pages,
            current_page=current_page
        )
    )


@router.post("/{peer_id}/approve", response_model=schemas.PeerRegistryRead)
async def approve_peer_registry(
    peer_id: int,
    db: AsyncSession = Depends(get_db),
    current_admin: models.Developer = Security(security.require_admin_flag("admin_federation"))
) -> schemas.PeerRegistryRead:
    """Approve a pending peer registry request.
    
    Updates status to 'ACTIVE' and sets approval metadata.
    Future enhancement: Generate shared secret or public key for inter-registry auth.
    
    Requires: Admin Developer JWT authentication
    """
    db_peer = await crud_peer_registry.get_peer_registry_by_id(db, peer_id)
    
    if not db_peer:
        raise HTTPException(status_code=404, detail="Peer registry not found")
    
    if db_peer.status != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot approve peer registry with status '{db_peer.status}'"
        )
    
    # Update status to ACTIVE with admin info
    updated_peer = await crud_peer_registry.update_peer_registry_status(
        db, db_peer, "ACTIVE", admin_id=current_admin.id
    )

    # TODO: Future - Generate and store shared secret or public key
    await _notify_peer(
        updated_peer, "federation_peer_approved",
        "TheProtocol — Your registry federation request was approved",
        {"approved_at": _now_iso()},
    )

    return schemas.PeerRegistryRead.model_validate(updated_peer)


@router.post("/{peer_id}/reject", response_model=schemas.PeerRegistryRead)
async def reject_peer_registry(
    peer_id: int,
    db: AsyncSession = Depends(get_db),
    current_admin: models.Developer = Security(security.require_admin_flag("admin_federation"))
) -> schemas.PeerRegistryRead:
    """Reject a pending peer registry request.
    
    Updates status to 'REJECTED'.
    
    Requires: Admin Developer JWT authentication
    """
    db_peer = await crud_peer_registry.get_peer_registry_by_id(db, peer_id)
    
    if not db_peer:
        raise HTTPException(status_code=404, detail="Peer registry not found")
    
    if db_peer.status != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot reject peer registry with status '{db_peer.status}'"
        )
    
    # Update status to REJECTED
    updated_peer = await crud_peer_registry.update_peer_registry_status(
        db, db_peer, "REJECTED", admin_id=current_admin.id
    )

    await _notify_peer(
        updated_peer, "federation_peer_rejected",
        "TheProtocol — Your registry federation request",
        {"rejected_at": _now_iso()},
    )

    return schemas.PeerRegistryRead.model_validate(updated_peer)


@router.post("/{peer_id}/deactivate", response_model=schemas.PeerRegistryRead)
async def deactivate_peer_registry(
    peer_id: int,
    reason: Optional[str] = Query(None, max_length=64),   # V0688 87-FU: the row's column holds 64; a longer one was cut or refused after the audit row was kept
    db: AsyncSession = Depends(get_db),
    current_admin: models.Developer = Security(security.require_admin_flag("admin_federation"))
) -> schemas.PeerRegistryRead:
    """Deactivate an active peer registry.
    
    Updates status to 'INACTIVE'.
    
    Requires: Admin Developer JWT authentication
    """
    db_peer = await crud_peer_registry.get_peer_registry_by_id(db, peer_id)
    
    if not db_peer:
        raise HTTPException(status_code=404, detail="Peer registry not found")
    
    if db_peer.status != "ACTIVE":
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot deactivate peer registry with status '{db_peer.status}'"
        )
    
    # V0687 87-EV: what was typed is kept in the audit log, in the status change's own transaction
    audit_id = None
    if reason:
        audit_id = act_words.keep(db, action="peer.deactivated", actor=act_words.administrator(current_admin),
                                  target_type="peer_registry", target_id=peer_id, words={"reason": reason}, severity="warning")
    # Update status to INACTIVE — P2-004: include admin_id for audit trail
    updated_peer = await crud_peer_registry.update_peer_registry_status(
        db, db_peer, "INACTIVE", admin_id=current_admin.id, reason=reason, audit_id=audit_id
    )
    
    return schemas.PeerRegistryRead.model_validate(updated_peer)


@router.post("/{peer_id}/accept-card-identity", response_model=schemas.PeerRegistryRead)
async def accept_peer_card_identity(
    peer_id: int,
    body: schemas.PeerCardIdentityAccept,
    db: AsyncSession = Depends(get_db),
    current_admin: models.Developer = Security(security.require_admin_flag("admin_federation"))
) -> schemas.PeerRegistryRead:
    """Accept the identity a peer's registry card answers under now (V0686 86-NW).

    When a peer's card moves to a name this frame did not know, the card sync keeps the identity it had accepted
    (card_identity), records since when the card answers under another one (card_identity_moved_at) and publishes
    federation_peer_card_identity_moved. After checking that the peer renamed itself on purpose, an admin accepts the
    new identity here, naming the identity they saw (card_identity_now): the row takes it and the move clears. When the
    cached card answers under another identity by then, the click is refused (409) and nothing changes.

    Requires: Admin Developer JWT authentication (admin_federation)
    """
    db_peer = await crud_peer_registry.get_peer_registry_by_id(db, peer_id)
    if not db_peer:
        raise HTTPException(status_code=404, detail="Peer registry not found")
    now_identity = crud_peer_registry.card_identity_of(db_peer.cached_registry_card)
    if now_identity is None:
        raise HTTPException(status_code=409, detail=(
            f"peer registry {peer_id} has no cached registry card that names an identity: there is nothing to accept "
            "(the card sync accepts the identity of the first card it caches; a row marked moved because its card names "
            "none clears when a card answers under the accepted identity again)"))
    seen = body.identity.strip()
    if seen.casefold() != now_identity.casefold():
        raise HTTPException(status_code=409, detail=(
            f"peer registry {peer_id}'s cached card answers under {now_identity}, not under {seen}: nothing was "
            "accepted. Read the peer again (GET /api/v1/admin/federation/peers/all, card_identity_now) and accept "
            "what it shows."))
    before, moved_at = db_peer.card_identity, db_peer.card_identity_moved_at
    db_peer.card_identity = now_identity
    db_peer.card_identity_moved_at = None
    from ..services.admin_audit import log_admin_action
    await log_admin_action(db, action="peer_registry.card_identity.accept", actor_id=str(current_admin.id),
                           target_type="peer_registry", target_id=str(peer_id), severity="warning",
                           details={"peer": db_peer.name, "accepted_before": before, "accepted_now": now_identity,
                                    "moved_since": moved_at.isoformat() if moved_at else None})
    await db.commit()
    await db.refresh(db_peer)
    from ..services import federation_reachability
    gauge = {now_identity: 0}
    if before and before != now_identity:
        gauge[before] = 0      # the identity no row accepts any more: its series is written 0 here
    federation_reachability.publish_card_identity_moves(gauge)
    logger.info("[Federation] peer %s: card identity %s accepted by developer %s (was %s)",
                db_peer.name, now_identity, current_admin.id, before)
    return schemas.PeerRegistryRead.model_validate(db_peer)


@router.post("/{peer_id}/reactivate", response_model=schemas.PeerRegistryRead)
async def reactivate_peer_registry(
    peer_id: int,
    db: AsyncSession = Depends(get_db),
    current_admin: models.Developer = Security(security.require_admin_flag("admin_federation"))
) -> schemas.PeerRegistryRead:
    """Reactivate an inactive peer registry.
    
    Updates status back to 'ACTIVE'.
    
    Requires: Admin Developer JWT authentication
    """
    db_peer = await crud_peer_registry.get_peer_registry_by_id(db, peer_id)
    
    if not db_peer:
        raise HTTPException(status_code=404, detail="Peer registry not found")
    
    if db_peer.status != "INACTIVE":
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot reactivate peer registry with status '{db_peer.status}'"
        )
    # V0685 85-B3: a row a treaty's sever ended is never reactivated: a new federation with its root goes through the
    # partner path with a live opt-in (the invitation rail)
    from ..services.partner_treaty import row_was_severed
    if await row_was_severed(db, db_peer):
        raise HTTPException(status_code=409, detail=(
            f"peer registry {peer_id} was ended by a severed treaty with a partner root: it is never reactivated; a new "
            "federation with its root goes through the frame invitation rail, on the partner path, with a live opt-in"))
    
    # Update status to ACTIVE
    updated_peer = await crud_peer_registry.update_peer_registry_status(
        db, db_peer, "ACTIVE", admin_id=current_admin.id
    )
    # The TEG partner rule (ledgergate3): the PeerDeactivated reactor removed its TEG partner and no leg adds it back.
    try:
        from agentvault_registry.background_tasks.reactor_helpers import register_peer_partner_on_teg
        await register_peer_partner_on_teg(db, updated_peer.name, source_label="peer-reactivate")
    except Exception as exc:  # noqa: BLE001  non-fatal: this frame's next leg to the peer adds it too
        logger.warning(f"[admin_federation] TEG partner re-registration for peer {peer_id} failed: {exc}")
    
    return schemas.PeerRegistryRead.model_validate(updated_peer)


@router.get("/all", response_model=schemas.PeerRegistryListResponse)
async def list_all_peer_registries(
    status: Optional[str] = Query(None, description="Filter by status"),
    skip: int = Query(0, ge=0, description="Number of items to skip"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum number of items to return"),
    db: AsyncSession = Depends(get_db),
    current_admin: models.Developer = Security(security.require_admin_flag("admin_federation"))
) -> schemas.PeerRegistryListResponse:
    """List all peer registries with optional status filter.
    
    Admin endpoint to view all peer registries regardless of status.
    
    Requires: Admin Developer JWT authentication
    """
    # Build the query
    stmt = select(models.PeerRegistry)
    
    if status:
        stmt = stmt.filter(models.PeerRegistry.status == status)
    
    # Get total count for pagination
    count_stmt = select(func.count()).select_from(models.PeerRegistry)
    if status:
        count_stmt = count_stmt.filter(models.PeerRegistry.status == status)
    count_result = await db.execute(count_stmt)
    total_count = count_result.scalar()
    
    # Get paginated results: ordered by the key before the page (V0680 80-PL: pages that partition the list)
    stmt = crud_peer_registry.page(stmt, skip, limit)
    result = await db.execute(stmt)
    peer_registries = result.scalars().all()
    
    # Calculate pagination info
    total_pages = math.ceil(total_count / limit) if limit > 0 else 1
    current_page = (skip // limit) + 1 if limit > 0 else 1
    
    return schemas.PeerRegistryListResponse(
        items=[schemas.PeerRegistryRead.model_validate(pr) for pr in peer_registries],
        pagination=schemas.PaginationInfo(
            total_items=total_count,
            limit=limit,
            offset=skip,
            total_pages=total_pages,
            current_page=current_page
        )
    )


# ── V0692 92-CN point 6: the ledger's partners, and what was taken off ──
# What took a partner off, and the act here that adds it again (read by the page).
_PUT_BACK = {"PeerRegistryDeactivated": "reactivate_peer", "RegistryQuarantined": "lift_quarantine",
             "FederationLicenseSuspended": "reinstate_licence"}


@partners_router.get("/ledger-partners", summary="The ledger's partners beside this registry's active peers")
async def ledger_partner_list(
    db: AsyncSession = Depends(get_db),
    current_admin: models.Developer = Security(security.require_admin_flag("admin_federation")),
):
    """
    The partners the ledger holds (`holds`, null when the ledger cannot be asked), the active peers of this registry it
    does not hold (`missing`), and what was taken off and not added here since (`taken_off`: when, by what, whether the
    ledger has answered the removal, and the act that puts it back). Read only; nothing is told to the ledger.
    """
    from .. import database
    from ..background_tasks import teg_partner_keeper as keeper
    from ..background_tasks.reactor_helpers import partner_note_key, removed_partners
    from ..services.cloud_provisioner import _safe_name
    removed = await removed_partners()
    if removed is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="The list of removals cannot be read; try again.")
    listed = await keeper.ledger_partners()
    eligible = await keeper.eligible_partners(database.AsyncSessionLocal)
    peers = {partner_note_key(f"teg-{_safe_name(n or '')}"): (i, n)
             for i, n in (await db.execute(select(models.PeerRegistry.id, models.PeerRegistry.name))).all()}
    own, held = listed if listed is not None else (None, None)
    held_keys = {partner_note_key(t) for t in held or ()}
    return {
        "ledger": own,
        "holds": None if held is None else sorted(held),
        "missing": None if held is None else [
            {"teg_id": teg_id, "name": name} for teg_id, name in sorted(eligible.items())
            if teg_id != own and partner_note_key(teg_id) not in held_keys],
        "taken_off": [
            {"teg_id": row.teg_id, "peer_id": peers.get(key, (None, None))[0], "name": peers.get(key, (None, None))[1],
             "at": row.since.astimezone(timezone.utc).isoformat(),
             "by": row.by, "heard": row.heard, "put_back": _PUT_BACK.get(row.by)}
            for key, row in sorted(removed.items(), key=lambda item: item[1].since, reverse=True)],
    }
