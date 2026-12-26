"""V0677 77-KH: a known frame's public documents, read through this registry (GET /api/v1/public/frame-documents).

The registry card's plate (services/registryCard/plate.ts) verifies a regulatory certificate in the reader's browser
against the regulator's own documents: its federation licence (the key), its signed withdrawal list, and, for the
licence's chain, the genesis's licence and its signed list of the licences it issued. Read from the browser those are
cross-origin requests, and a host that sends no CORS header draws no plate at all. This route reads them server-side
instead, so the plate never depends on another host's CORS.

Rules (an open proxy is the risk, so the route takes no URL):
- `trust_domain` must name a frame of this registry's frame manifest whose card signature verified (or this registry
  itself), and its public URL must be https on a DNS name (core/federation_view, the one place those rules live);
- `doc` is one of three fixed well-known paths;
- one GET, no redirects, no credentials, a timeout, a size cap; the body must be a JSON object;
- the copy is kept briefly per worker, with its source URL and the time it was read; a document that could not be read
  says why (`error`) and keeps the upstream status when there was one. The body is the document as served: the plate
  checks its signatures itself.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query

from agentvault_registry.core import peer_reader

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/public", tags=["Public"])

DOCS: Dict[str, str] = {
    "licence": "/.well-known/federation-licence.json",
    "regulatory_certificates": "/.well-known/regulatory-certificates.json",
    "licences": "/.well-known/federation-licences.json",
}
MAX_BYTES = int(os.getenv("FRAME_DOCUMENTS_MAX_BYTES", str(256 * 1024)))
TIMEOUT_S = float(os.getenv("FRAME_DOCUMENTS_TIMEOUT_S", "6"))
TTL_S = float(os.getenv("FRAME_DOCUMENTS_CACHE_SEC", "120"))
ERROR_TTL_S = 30.0   # a document that could not be read is asked again sooner

_cache: Dict[Tuple[str, str], Tuple[float, float, Dict[str, Any]]] = {}   # (read at, keep for, the answer)


def _norm_td(v: Any) -> str:
    return str(v or "").strip().lower().removeprefix("spiffe://").strip("/")


def origin_for(manifest: Optional[Dict[str, Any]], trust_domain: str) -> Optional[str]:
    """The https origin of a verified frame (or this registry) with this trust domain, else None. An operator shares its
    frame's trust domain: the FRAME's entry answers."""
    if not manifest or not trust_domain:
        return None
    from ..core.federation_view import ROLE_FRAME, web_origin
    entries = [dict(manifest.get("self") or {}, verified=True)] + [dict(p) for p in (manifest.get("peers") or [])]
    hits = [e for e in entries if _norm_td(e.get("trust_domain")) == trust_domain and e.get("verified")]
    hits.sort(key=lambda e: 0 if e.get("role") == ROLE_FRAME else 1)
    for e in hits:
        o = web_origin(e.get("public_url"))
        if o and urlsplit(o).scheme == "https":
            return o
    return None


async def fetch_document(url: str) -> Dict[str, Any]:
    """One GET of a public JSON document: {status, body, error}. Never raises."""
    try:
        # the caller's own cap (MAX_BYTES) answers a document just over it; the bound's is 64 KB above, so a far larger answer is refused there
        async with peer_reader.client("frame_document", cls="D1", mode="row", max_bytes=MAX_BYTES + 64 * 1024,
                                      timeout=TIMEOUT_S) as c:
            async with c.stream("GET", url, headers={"Accept": "application/json"}) as r:
                if r.status_code != 200:
                    return {"status": r.status_code, "body": None, "error": f"the frame answered {r.status_code}"}
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        return {"status": 200, "body": None, "error": f"the document is larger than {MAX_BYTES} bytes"}
    except peer_reader.PeerAnswerRefused as e:
        if e.reason == "too_large":
            return {"status": 200, "body": None, "error": f"the document is larger than {MAX_BYTES} bytes"}
        return {"status": None, "body": None, "error": "the frame could not be reached (PeerAnswerRefused)"}
    except httpx.TimeoutException:
        return {"status": None, "body": None, "error": f"the frame did not answer within {TIMEOUT_S:g} s"}
    except httpx.HTTPError as e:
        return {"status": None, "body": None, "error": f"the frame could not be reached ({type(e).__name__})"}
    try:
        body = json.loads(bytes(buf).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {"status": 200, "body": None, "error": "the document is not JSON"}
    if not isinstance(body, dict):
        return {"status": 200, "body": None, "error": "the document is not a JSON object"}
    return {"status": 200, "body": body, "error": None}


@router.get("/frame-documents")
async def frame_documents(
    trust_domain: str = Query(..., max_length=253, description="a frame of this registry's frame manifest, by trust domain"),
    doc: str = Query(..., description="licence | regulatory_certificates | licences"),
) -> Dict[str, Any]:
    """A known frame's public document (its licence, its regulatory certificates' withdrawal list, or the list of the
    licences it issued), read by this registry and kept briefly, with where and when it was read."""
    td = _norm_td(trust_domain)
    if doc not in DOCS:
        raise HTTPException(status_code=422, detail=f"doc must be one of: {', '.join(DOCS)}")
    now = time.monotonic()
    hit = _cache.get((td, doc))
    if hit and now - hit[0] < hit[1]:
        return {**hit[2], "cached": True}
    from ..core.federation_view import manifest_now
    origin = origin_for(await manifest_now(), td)
    if not origin:
        raise HTTPException(status_code=404, detail="no frame with a verified card and an https address has this trust domain here")
    source = origin + DOCS[doc]
    got = await fetch_document(source)
    out = {"trust_domain": td, "doc": doc, "source": source,
           "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **got}
    if got["error"]:
        logger.info("[frame-documents] %s %s: %s", td, doc, got["error"])
    _cache[(td, doc)] = (now, ERROR_TTL_S if got["error"] else TTL_S, out)
    return {**out, "cached": False}
