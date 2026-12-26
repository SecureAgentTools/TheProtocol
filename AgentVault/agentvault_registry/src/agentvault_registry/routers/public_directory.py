"""§MTLSGAP (2026-09-08) — the console reads the federated index THROUGH this registry, over mTLS.

Is mTLS set up to the Directory, as everywhere else? It was not, in either direction. The Directory held no SVID at all, and
the console reached it over a hand-added `location /directory/ { proxy_pass http://127.0.0.1:8600/; }`
on the host vhost — plain http on loopback, with no identity on either end.

WHY A REGISTRY ROUTE AND NOT A CLIENT CERT ON THE HOST VHOST.
Host nginx could present a client certificate, but only by keeping a copy of an SVID's PRIVATE KEY
on the host filesystem, refreshed by cron against a 4-hour TTL. That is a new secret at rest and a
new way to fail quietly (a stale copy 401s and the strip renders empty — the §FXSTRAND shape). The
registry already holds a live, auto-rotating SVID for exactly this kind of hop, so the hop moves
here instead.

IT ALSO DELETES A LANE. §FRAMELIC's finding was that this capability needs THREE hand-added things
(the `/directory/` proxy, `DIRECTORY_PUBLIC_URL`, `DISCOVERY_VIA_DIRECTORY`) and a clean reprovision
removed the whole feature without erroring — *"its always the allow same origin problem with a new
standup."* With the index addressed as `/api/v1/public/directory`, the console vhost needs no
Directory lane at all: it falls through `location /` to the registry like every other API path. One
fewer thing a standup can forget.

⚠ THIS IS A FIXED-TARGET PROXY, NOT A RELAY. The upstream is `DIRECTORY_MTLS_URL` (server-side env)
and nothing in the request can change it; only POST /graphql is forwarded; the body is size-capped;
and the response is passed through unchanged so a GraphQL error still arrives as a GraphQL error
rather than becoming an empty list (a lane that renders "nobody is out there" on a broken index is
telling the reader a different sentence).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from agentvault_registry import database
from agentvault_registry.core import peer_reader

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/public/directory", tags=["Public"])

# 256 KB: a GraphQL query with variables is a few KB. Anything larger is not this rail's traffic.
_MAX_BODY = 256 * 1024
_TIMEOUT = 20.0


def _upstream() -> str:
    """The index the GraphQL and health reads go to: DIRECTORY_MTLS_URL, else the first of DIRECTORY_MTLS_URLS (V0674 74-X3: the
    registries read asks every index, services/directory_registries.read_indexes)."""
    one = (os.getenv("DIRECTORY_MTLS_URL", "") or "").strip().rstrip("/")
    if one:
        return one
    from agentvault_registry.services.directory_registries import index_urls
    urls = index_urls()
    return urls[0] if urls else ""


# ── V0672 72-OP2: a cloud operator reads its frame's Directory through its OWN registry ───────────────────────────────────
# One flag writes every half (CLAUDE.md PART 1: a capability with several halves is written by one flag): with
# DIRECTORY_VIA_PARENT on, an operator (which holds no index of its own) answers the three reads below by relaying them to its
# parent frame over the federation lane it already holds (core/parent_lane: the parent's mTLS federation address, this
# registry's SVID, the /api/v1/federation/directory aliases further down), and its registry-config advertises its OWN
# /api/v1/public/directory, so the console reads the index same-origin. The earlier shape (§OPDIST) pointed the operator's
# console at the frame's public path, cross-origin, and was written only by a provisioner that the production operators predate.
PARENT_PATH = "/api/v1/federation/directory"


def via_parent() -> bool:
    """This registry relays the Directory to its parent frame: the flag is on and it has no index of its own (a frame with
    DIRECTORY_MTLS_URL never relays)."""
    on = (os.getenv("DIRECTORY_VIA_PARENT", "false") or "false").strip().lower() in ("1", "true", "yes", "on")
    return on and not _upstream()


def advertised_url() -> str:
    """The Directory address registry-config gives the console: DIRECTORY_PUBLIC_URL where it is set (a frame, unchanged),
    else, relaying, this registry's own public path; else none."""
    configured = (os.getenv("DIRECTORY_PUBLIC_URL", "") or "").strip()
    if configured:
        return configured
    if via_parent():
        from agentvault_registry.core.federation_view import web_origin
        from agentvault_registry.core.public_url import public_base_url_static
        origin = web_origin(public_base_url_static())
        return f"{origin}/api/v1/public/directory" if origin else "/api/v1/public/directory"
    return ""


def discovery_enabled() -> bool:
    """Whether the console offers the index beside its own discovery: DISCOVERY_VIA_DIRECTORY with an address (a frame), or
    the relay's one flag (an operator)."""
    flag = (os.getenv("DISCOVERY_VIA_DIRECTORY", "false") or "false").strip().lower() in ("1", "true", "yes", "on")
    return (flag and bool((os.getenv("DIRECTORY_PUBLIC_URL", "") or "").strip())) or via_parent()


def _named(status: int, message: str) -> Response:
    import json as _json
    return Response(content=_json.dumps({"errors": [{"message": message}]}), status_code=status, media_type="application/json")


async def _relay(db, method: str, sub: str, body: Optional[bytes] = None) -> Response:
    """One read relayed to the parent frame's federation alias, its answer passed through unchanged; every way it cannot
    be made is named (an unknown lane, no SVID, a parent that predates the alias, an unreachable parent), never an empty
    list."""
    from agentvault_registry.core import parent_lane
    origin = await parent_lane.resolve_origin(db)
    try:
        await db.rollback()   # the peer read is done: no pooled connection waits on the parent
    except Exception:  # noqa: BLE001
        pass
    if not origin:
        return _named(503, "this registry's parent frame is not reachable over the federation lane yet")
    verify = parent_lane.client_verify(origin)
    if verify is None:
        return _named(503, "this registry holds no SVID to present on its parent frame's federation lane")
    url = f"{origin}{PARENT_PATH}{sub}"
    try:
        async with peer_reader.client("directory_parent_relay", cls="D2", mode="operator", page="directory_page", timeout=_TIMEOUT,
                                      verify=verify) as client:
            r = await client.request(method, url, content=body,
                                     headers={"Content-Type": "application/json"} if body is not None else None)
    except Exception as e:  # noqa: BLE001
        logger.warning("[directory] the parent frame's Directory unreachable at %s: %s", url, type(e).__name__)
        return _named(502, "the parent frame's Directory is unreachable")
    if parent_lane.route_missing(r.status_code, r.text):
        return _named(502, "the parent frame does not serve the Directory on its federation lane yet")
    return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))


def _client_kwargs(url: str) -> dict:
    """The SVID to present, and what to verify the far side with.

    The rule is the target's, not ours: port 443 (or a default) is a public host with a webPKI
    certificate, so the system CAs are right and the SPIRE bundle would refuse it; any other port
    is a SPIRE-served endpoint on the fabric, where the reverse holds. Getting this backwards is
    the §FABRICVERIFY class — a chooser that looks correct and fails one whole population.
    """
    kwargs: dict = {"timeout": _TIMEOUT}
    try:
        # ⚠ THE PACKAGE EXPORTS THE INSTANCE, NOT THE MODULE. `from ..identity import svid_client`
        # is the singleton every other caller in this codebase uses (federation_helper,
        # frame_invitations, guild, teg_integration_mtls). Reaching for `<module>.svid_client`
        # instead raises AttributeError, which the except below turns into "no SVID available" —
        # a real state that this is not. Measured live: the first EU wiring logged "dialing the
        # index WITHOUT a client SVID" and then CERTIFICATE_VERIFY_FAILED, and the only reason
        # that was diagnosable in one read is that the warning names what the path IS.
        from agentvault_registry.identity import svid_client
        cfg = svid_client.get_client_cert_config(url)
        if cfg:
            kwargs["cert"] = cfg["cert"]
            kwargs["verify"] = cfg["verify"]
            return kwargs
    except Exception as e:  # noqa: BLE001
        # LOUD, not debug: "the SVID client says it has no config" is a posture; "I could not even
        # ask it" is a defect, and they must not read the same.
        logger.warning("[directory] could not read the SVID config (%s: %s) — this is a WIRING "
                       "fault, not a posture", type(e).__name__, e)
    # UNKNOWN IS NOT EMPTY: with no SVID we still make the call (an index the console cannot read
    # is a worse outcome than one it reads without presenting a certificate) — but the far side
    # runs `ssl_verify_client on`, so this path is what a REFUSAL looks like, and it says so.
    logger.warning("[directory] dialing the index WITHOUT a client SVID — a gateway that verifies "
                   "clients will refuse this at the handshake")
    return kwargs


@router.post("/graphql")
async def directory_graphql(request: Request, db=Depends(database.get_db)) -> Response:
    """Forward one GraphQL query to the federated index over mTLS, and return its answer verbatim (an operator: through its
    parent frame, V0672 72-OP2)."""
    up = _upstream()
    if not up and via_parent():
        body = await request.body()
        if len(body) > _MAX_BODY:
            return Response(content='{"errors":[{"message":"query too large"}]}', status_code=413, media_type="application/json")
        return await _relay(db, "POST", "/graphql", body)
    if not up:
        # Named, not silent: an unconfigured index is a posture, and the console shows the strip
        # only when `directory_url` is set, so this is reachable mainly by a direct caller.
        return Response(content='{"errors":[{"message":"no federated index is configured on this registry"}]}',
                        status_code=503, media_type="application/json")
    body = await request.body()
    if len(body) > _MAX_BODY:
        return Response(content='{"errors":[{"message":"query too large"}]}',
                        status_code=413, media_type="application/json")
    try:
        async with peer_reader.client("directory_index_graphql", cls="D2", mode="operator", page="directory_page",
                                      **_client_kwargs(up)) as client:
            r = await client.post(f"{up}/graphql", content=body,
                                  headers={"Content-Type": "application/json"})
        return Response(content=r.content, status_code=r.status_code,
                        media_type=r.headers.get("content-type", "application/json"))
    except Exception as e:  # noqa: BLE001
        # The failure is REPORTED, in the shape the caller parses. A lane that swallows this
        # renders an empty index, which reads as "nobody is out there".
        logger.warning("[directory] index unreachable at %s: %s", up, e)
        return Response(content='{"errors":[{"message":"the federated index is unreachable"}]}',
                        status_code=502, media_type="application/json")


@router.get("/health")
async def directory_health(db=Depends(database.get_db)) -> Response:
    """The index's own health, read over the same mTLS hop, so a reader can tell an index that is
    down from a lane that is misconfigured, which the strip alone cannot."""
    up = _upstream()
    if not up and via_parent():
        return await _relay(db, "GET", "/health")
    if not up:
        return Response(content='{"configured":false}', status_code=200, media_type="application/json")
    try:
        async with peer_reader.client("directory_index_health", cls="D1", mode="operator", **_client_kwargs(up)) as client:
            r = await client.get(f"{up}/health")
        return Response(content=r.content, status_code=r.status_code,
                        media_type=r.headers.get("content-type", "application/json"))
    except Exception as e:  # noqa: BLE001
        logger.warning("[directory] health unreachable at %s: %s", up, e)
        return Response(content='{"configured":true,"reachable":false}', status_code=502,
                        media_type="application/json")


@router.get("/registries")
async def directory_registries(db=Depends(database.get_db)) -> JSONResponse:
    """V0663, the Directory read path: the registries the federated index knows, each card verified HERE against the key
    at the origin the card itself names (services/directory_registries). The index can omit a card, never vouch for one;
    a row whose card does not verify carries only the index's words. Each verified registry is marked self, peer, known
    or candidate against this registry's peer rows, which are only read. A broken index answers 502 with its reason,
    never an empty list; the answer is kept for RESULT_CACHE_SEC."""
    import json as _json
    from agentvault_registry.core.public_url import public_base_url_static
    from agentvault_registry.services import directory_registries as dr

    if not _upstream() and via_parent():
        # V0672 72-OP2: the frame's answer, each verified registry marked again against THIS registry (self, its peers)
        import json as _json
        relayed = await _relay(db, "GET", "/registries")
        if relayed.status_code != 200:
            return relayed
        try:
            answer = _json.loads(relayed.body)
        except ValueError:
            return _named(502, "the parent frame's Directory answered something that is not JSON")
        # this registry's web origin (an operator's PUBLIC_URL carries its :8443 federation port, which no card names)
        from agentvault_registry.core.federation_view import web_origin
        dr.remark_relations(answer, peers=await dr.load_peers(db),
                            own_public_url=web_origin(public_base_url_static()) or public_base_url_static())
        return JSONResponse(answer)
    if not _upstream():
        return JSONResponse({"configured": False, "registries": []})
    redis = await dr.redis_handle()
    if redis is None:
        # without a cache every reader's request would fetch every registry's key set again
        return JSONResponse({"configured": True, "error": "this registry's cache is unavailable; try again shortly"},
                            status_code=503, headers={"Retry-After": "30"})
    try:
        raw = await redis.get(dr.RESULT_KEY)
        if raw is not None:
            return JSONResponse(_json.loads(raw.decode() if isinstance(raw, (bytes, bytearray)) else raw))
    except Exception:  # noqa: BLE001 — a cache that cannot answer: read afresh
        pass
    peers = await dr.load_peers(db)
    try:
        await db.rollback()   # the read is done: no pooled connection waits on the index or the key fetches
    except Exception:  # noqa: BLE001
        pass
    try:
        # V0674 74-X3: every configured index (DIRECTORY_MTLS_URLS), their union; a failed index is named, the others answer
        result = await dr.read_indexes(peers=peers, own_public_url=public_base_url_static(), redis=redis)
    except dr.IndexUnavailable as e:
        return JSONResponse({"configured": True, "error": str(e)}, status_code=502)
    body = {"configured": True, **result}
    try:
        await redis.set(dr.RESULT_KEY, _json.dumps(body), ex=dr.RESULT_CACHE_SEC)
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse(body)


# V0672 72-OP2: the frame's side. Its cloud operators read the Directory over the federation lane: the frame's nginx-federation
# forwards /api/v1/federation/ with the operator's certificate vouched, and these aliases answer only such a request
# (core/mtls_auth.require_vouched_peer_cert); they are the three public reads above, unchanged.
from agentvault_registry.core.federation_auth import require_peer_registry_identity  # noqa: E402
from agentvault_registry.core.mtls_auth import require_vouched_peer_cert  # noqa: E402

# the terminator's vouching first, then an admitted peer's identity (as the IRONHAND aliases' own handlers ask): only this
# frame's peers read its index this way, and the route is a peer route (mTLSPeer) where the reference and the auth tiers read it
federation_router = APIRouter(prefix=PARENT_PATH, tags=["Public"],
                              dependencies=[Depends(require_vouched_peer_cert), Depends(require_peer_registry_identity)])
federation_router.add_api_route("/graphql", directory_graphql, methods=["POST"],
                                summary="The federated index's GraphQL for a cloud operator of this frame (the federation lane)")
federation_router.add_api_route("/health", directory_health, methods=["GET"],
                                summary="The federated index's health for a cloud operator of this frame (the federation lane)")
federation_router.add_api_route("/registries", directory_registries, methods=["GET"],
                                summary="The registries the federated index knows, for a cloud operator of this frame (the federation lane)")
