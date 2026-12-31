"""API endpoints for federated peer registry management (developer-facing)."""
from typing import List, Optional
import math
import logging

logger = logging.getLogger(__name__)

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from .. import schemas, models
from ..database import get_db
from .. import security
from ..security import get_current_developer
from ..middleware.rate_limiter import shared_limiter as limiter
from ..crud import crud_peer_registry

router = APIRouter(prefix="/federation/peers", tags=["Federation Peers"])


@router.post("/", response_model=schemas.PeerRegistryRead, status_code=status.HTTP_201_CREATED)
async def register_peer_registry(
    peer_data: schemas.PeerRegistryCreate,
    db: AsyncSession = Depends(get_db),
    current_developer: models.Developer = Security(get_current_developer)
) -> schemas.PeerRegistryRead:
    """Register a new peer registry request.
    
    This endpoint allows developers to submit a request to register their
    TheProtocol Registry instance as a peer. The request will be pending
    approval by an administrator.
    
    Requires: Developer JWT authentication
    """
    try:
        db_peer = await crud_peer_registry.create_peer_registry_request(
            db=db,
            owner_id=current_developer.id,
            peer_data=peer_data
        )
        return schemas.PeerRegistryRead.model_validate(db_peer)
    except ValueError as e:
        logger.error(f"Internal error: {e}")
        raise HTTPException(status_code=400, detail="An internal error occurred")
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to create peer registry request")


@router.get("/", response_model=schemas.PeerRegistryPublicListResponse)
async def list_public_peer_registries(
    skip: int = Query(0, ge=0, description="Number of items to skip"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum number of items to return"),
    db: AsyncSession = Depends(get_db)
) -> schemas.PeerRegistryPublicListResponse:
    """List all publicly approved (ACTIVE) peer registries.
    
    This endpoint is public and does not require authentication.
    Only peer registries with status='ACTIVE' are returned, without their administrators' contact e-mail (the admin
    federation routes, and the owner's GET /federation/peers/my/registrations, carry it).
    """
    # Get active peer registries
    peer_registries = await crud_peer_registry.list_active_peer_registries(db, skip=skip, limit=limit)
    
    # Get total count for pagination
    total_count = await crud_peer_registry.count_active_peer_registries(db)
    
    # Calculate pagination info
    total_pages = math.ceil(total_count / limit) if limit > 0 else 1
    current_page = (skip // limit) + 1 if limit > 0 else 1
    
    return schemas.PeerRegistryPublicListResponse(
        items=[schemas.PeerRegistryPublicRead.model_validate(pr) for pr in peer_registries],
        pagination=schemas.PaginationInfo(
            total_items=total_count,
            limit=limit,
            offset=skip,
            total_pages=total_pages,
            current_page=current_page
        )
    )


@router.get("/{peer_id}", response_model=schemas.PeerRegistryPublicRead)
async def get_public_peer_registry(
    peer_id: int,
    db: AsyncSession = Depends(get_db)
) -> schemas.PeerRegistryPublicRead:
    """Get details of a publicly approved peer registry.
    
    This endpoint is public and does not require authentication.
    Only returns details if the peer registry status is 'ACTIVE', without its administrator's contact e-mail.
    """
    db_peer = await crud_peer_registry.get_peer_registry_by_id(db, peer_id)
    
    if not db_peer:
        raise HTTPException(status_code=404, detail="Peer registry not found")
    
    if db_peer.status != "ACTIVE":
        raise HTTPException(status_code=404, detail="Peer registry not found")
    
    return schemas.PeerRegistryPublicRead.model_validate(db_peer)


@router.put("/{peer_id}", response_model=schemas.PeerRegistryRead)
async def update_owned_peer_registry(
    peer_id: int,
    update_data: schemas.PeerRegistryUpdate,
    db: AsyncSession = Depends(get_db),
    current_developer: models.Developer = Security(get_current_developer)
) -> schemas.PeerRegistryRead:
    """Update details of an owned peer registry.
    
    Developers can only update peer registries they own.
    Updateable fields: description, admin_contact_email, discovery_auth_info

    `confirm: true` (a federation administrator, the owner or not): confirm a peer row a crawl wrote. An administrator who does not own the row
    can send nothing else; a row an administrator already set is answered 409.
    
    Requires: Developer JWT authentication
    """
    db_peer = await crud_peer_registry.get_peer_registry_by_id(db, peer_id)
    
    if not db_peer:
        raise HTTPException(status_code=404, detail="Peer registry not found")

    confirming = bool(update_data.confirm)
    # V0688 87-CR: a crawl row's contact address is what says a crawl wrote it, and only a crawl writes one. A plain update neither sets that address
    # (schemas refuse it already) nor changes the address of a crawl-written row: that row becomes an administrator's through `confirm`, which
    # takes the acting administrator's own address, and through nothing else.
    from ..core.peer_credentials import crawl_written
    if confirming and "admin_contact_email" in update_data.model_fields_set:
        raise HTTPException(status_code=422, detail="A confirmation takes the administrator's own contact address: send confirm without admin_contact_email")
    if "admin_contact_email" in update_data.model_fields_set and crawl_written(db_peer):
        raise HTTPException(status_code=409, detail=(
            "This peer row was written by the registry's own discovery: its contact address changes only when an administrator confirms it "
            "(send confirm: true)"))
    if confirming:
        # V0688 87-CR: the one act on this route that is not the owner's: the same administrator check every federation admin route makes
        from ..security import require_admin_flag
        await require_admin_flag("admin_federation")(current_developer=current_developer)
        others = set(update_data.model_dump(exclude_unset=True)) - {"confirm"}
        if db_peer.owner_developer_id != current_developer.id and others:
            raise HTTPException(status_code=403, detail="An administrator who does not own this peer registry can only confirm it, not change it")
        try:
            await crud_peer_registry.confirm_crawl_written_peer(db, db_peer, current_developer)
        except crud_peer_registry.PeerNotCrawlWritten:
            raise HTTPException(status_code=409, detail="This peer row was set by an administrator: there is nothing to confirm")
    # Verify ownership
    elif db_peer.owner_developer_id != current_developer.id:
        raise HTTPException(status_code=403, detail="You can only update peer registries you own")
    
    # Update the peer registry
    updated_peer = await crud_peer_registry.update_peer_registry_details(db, db_peer, update_data)
    
    return schemas.PeerRegistryRead.model_validate(updated_peer)


@router.delete("/{peer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_owned_peer_registry(
    peer_id: int,
    db: AsyncSession = Depends(get_db),
    current_developer: models.Developer = Security(get_current_developer)
) -> Response:
    """Deactivate an owned peer registry.
    
    Developers can only deactivate peer registries they own.
    This sets the status to 'INACTIVE'.
    
    Requires: Developer JWT authentication
    """
    db_peer = await crud_peer_registry.get_peer_registry_by_id(db, peer_id)
    
    if not db_peer:
        raise HTTPException(status_code=404, detail="Peer registry not found")
    
    # Verify ownership
    if db_peer.owner_developer_id != current_developer.id:
        raise HTTPException(status_code=403, detail="You can only deactivate peer registries you own")
    
    # Update status to INACTIVE
    await crud_peer_registry.update_peer_registry_status(db, db_peer, "INACTIVE")

    # A1 (2026-07-24): federation.peer_removed was subscribable but never fired. Broadcast.
    import asyncio as _aio
    from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_event
    _aio.create_task(dispatch_webhook_event(
        "federation.peer_removed",
        {"peer_id": peer_id, "peer_name": db_peer.name, "base_url": db_peer.base_url,
         "removed_by_developer_id": current_developer.id},
        source_label="federation.peer_delete"))

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/my/registrations", response_model=schemas.PeerRegistryListResponse)
async def list_my_peer_registries(
    skip: int = Query(0, ge=0, description="Number of items to skip"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum number of items to return"),
    db: AsyncSession = Depends(get_db),
    current_developer: models.Developer = Security(get_current_developer)
) -> schemas.PeerRegistryListResponse:
    """List all peer registries owned by the current developer.
    
    Returns all peer registries regardless of status.
    
    Requires: Developer JWT authentication
    """
    # Get peer registries owned by current developer
    peer_registries = await crud_peer_registry.get_peer_registries_by_owner(
        db, current_developer.id, skip=skip, limit=limit
    )
    
    # Count total for pagination
    from sqlalchemy import select, func
    stmt = select(func.count()).select_from(models.PeerRegistry).filter(
        models.PeerRegistry.owner_developer_id == current_developer.id
    )
    result = await db.execute(stmt)
    total_count = result.scalar()
    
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


# V0691 91-PA: connect two networks again after a long absence. This first act reads and changes nothing.
def _a_person_only() -> None:
    """Comparing is a person's work: signed in, never with an API key or a session made from one."""
    if security.came_by_api_key():
        raise HTTPException(status_code=403, detail="This is done by a person signed in, never with an API key.")


@router.post("/{peer_id}/identity/look", summary="Read a partner's identity again and compare codes (changes nothing)")
@limiter.limit("10/hour")
async def look_at_partner_identity(
    request: Request,
    peer_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    admin: models.Developer = Security(security.require_admin_flag("admin_federation")),
):
    from ..services import partner_identity
    from ..services.frame_trust_manager import get_frame_trust_manager

    _a_person_only()
    peer = await db.get(models.PeerRegistry, peer_id)
    if peer is None:
        raise HTTPException(status_code=404, detail="Peer not found.")
    try:
        return await partner_identity.look(db, peer, get_frame_trust_manager())
    except partner_identity.Refused as refused:
        return JSONResponse(status_code=refused.status, content={"detail": refused.sentence, **refused.extra})


class UsePartnerIdentity(BaseModel):
    check_code: str = Field(..., min_length=1, max_length=200, description="The whole check code the other side gave")


@router.post("/{peer_id}/identity/use", summary="Put a partner's current identity in place, after comparing its check code")
@limiter.limit("10/hour")
async def use_partner_identity(
    request: Request,
    body: UsePartnerIdentity,
    peer_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    admin: models.Developer = Security(security.require_admin_flag("admin_federation")),
):
    from ..services import partner_identity
    from ..services.frame_trust_manager import get_frame_trust_manager

    _a_person_only()
    peer = await db.get(models.PeerRegistry, peer_id)
    if peer is None:
        raise HTTPException(status_code=404, detail="Peer not found.")
    try:
        return await partner_identity.use(db, peer, get_frame_trust_manager(), body.check_code, actor_id=admin.id)
    except partner_identity.Refused as refused:
        return JSONResponse(status_code=refused.status, content={"detail": refused.sentence, **refused.extra})
