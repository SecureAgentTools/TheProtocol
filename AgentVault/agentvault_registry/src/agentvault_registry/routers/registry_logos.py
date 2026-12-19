"""Batch B P5 O1 (order gwo_f2a49921, session-volume; reviewed by session-code): the registry logo routes (services/registry_logos says why).

  GET /api/v1/federation/registry-card/icon        this registry's own card icon, to a peer (a peer registry's identity is required; the proxy already passes /api/v1/federation/;
                                                   V0686 86-PJ: a frame of a partner root may read it too, as it may read the card: core/mtls_auth.PARTNER_FEDERATION_ROUTES)
  GET /api/v1/public/registry-cards/{name}/icon    an ACTIVE peer's logo by name, re-encoded and cached (public, as the card is)
The second takes a NAME and nothing else: the address comes from the card this registry stored for the peer, so the route cannot be pointed anywhere. A path on the peer is
read from the peer's federation route; an absolute address goes through the outbound guard, as /public/images does.
  200 the image  304 the ETag matched  404 no such card / names no icon / the peer does not serve it yet or holds none / could not be fetched (the detail says which)
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Security
from fastapi.responses import JSONResponse

from agentvault_registry import database
from agentvault_registry.core.federation_auth import require_peer_registry_identity
from agentvault_registry.routers.card_icons import icon_response
from agentvault_registry.services import card_icons
from agentvault_registry.services import registry_logos as rl

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Registry logos"])


def _not_here(detail: str) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": detail}, headers={"Cache-Control": "public, max-age=300"})


@router.get("/api/v1/federation/registry-card/icon", summary="This registry's own card icon, to a peer",
            responses={200: {"content": {"image/png": {}, "image/svg+xml": {}}}, 304: {}, 404: {}})
async def own_icon_to_peer(request: Request, db=Depends(database.get_db), peer_spiffe_id: str = Security(require_peer_registry_identity)):
    try:
        icon = await rl.own_icon(db)
    except card_icons.IconUnavailable as e:
        return _not_here(f"this registry's icon cannot be served ({e.reason})")
    if icon is None:
        return _not_here(f"this registry has {rl.NO_ICON_UPLOADED}")
    return icon_response(icon, request)


@router.get("/api/v1/public/registry-cards/{name}/icon", summary="A peer registry's logo, served from this registry",
            description=("The logo an ACTIVE peer's stored card names: a path on the peer is read once over the federation channel, an absolute address through the outbound guard; "
                         "re-encoded (a PNG, or an SVG rebuilt from an allowlist) and served from this origin. 404 with the reason."),
            responses={200: {"content": {"image/png": {}, "image/svg+xml": {}}}, 304: {}, 404: {}})
async def peer_logo_by_name(name: str, request: Request, db=Depends(database.get_db)):
    if not rl.valid_name(name):
        return _not_here(rl.sentence("no_card", name[:rl.MAX_NAME]))
    peer = await rl.peer_for_name(db, name)
    if peer is None:
        return _not_here(rl.sentence("no_card", name))
    address = peer["icon"]
    if not address:
        return _not_here(rl.sentence("no_icon", name))
    redis = await card_icons.redis_handle()
    try:
        await db.rollback()          # the reads are done: no pooled connection waits on a fetch
    except Exception:  # noqa: BLE001
        pass
    try:
        if rl.is_absolute(address):
            # an absolute address is the outbound guard's, exactly as /public/images fetches it (a peer on this host is refused there, by design: its path form is the way)
            icon = await card_icons.icon_for_url(address, redis=redis)
        elif address.startswith("/") and not address.startswith("//"):
            async def fetch(_key: str) -> bytes:
                # only a cache miss dials: the plan (one read of the ACTIVE peers) is made here, its transaction is closed, and then the network is waited on
                plan = await rl.dial_plan(db, peer["base_url"])
                try:
                    await db.rollback()
                except Exception:  # noqa: BLE001
                    pass
                return await rl.fetch_from_peer(plan)
            icon = await card_icons.icon_for_url(rl.cache_address(peer), redis=redis, fetch=fetch, ttl=rl.PEER_LOGO_TTL_SEC)
        else:
            return _not_here(rl.sentence("no_icon", name))
    except card_icons.IconUnavailable as e:
        return _not_here(rl.sentence(e.reason if e.reason in ("not_served", "peer_has_none") else "unreachable", name))
    return icon_response(icon, request)
