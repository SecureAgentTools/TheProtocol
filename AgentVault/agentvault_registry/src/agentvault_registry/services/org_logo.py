"""An organization's logo, hosted by its own registry (V0657 (b); 91-OL, sessionlogs2026/orders_v0691/DESIGN_91OL.md, decisions 1 and 2).

One place for what a logo is and how it is written, so the owner's upload (PUT /organizations/{id}/logo) and a look its members voted for
(services/content_changes, kind branding) judge a picture with the same two checks and write it the same way:

  judge          PNG or JPEG, the type read from the bytes (an SVG is refused: it can carry script), at most MAX_BYTES
  write/remove   one row of organization_logos per organization; the agents' cards move with it, so every peer shows the new logo with the
                 organization's mark. Neither commits: the caller's transaction holds the write and whatever goes with it.
  fetch_proposed the picture at a proposal's logo_url, read ONCE, when the change is proposed, through the outbound guard (site
                 org_logo_proposal): no redirect, FETCH_TOTAL_SEC for the whole read, and the read stops one byte past MAX_BYTES. The bytes are kept
                 with the change, so the members vote on the picture that is shown later and nobody can exchange it after the vote. No browser
                 and no later moment asks that host again.
"""
from __future__ import annotations

import asyncio
import hashlib
from typing import Any, Dict, Optional, Tuple

import httpx

MAX_BYTES = 256 * 1024
TYPES = {"png": "image/png", "jpeg": "image/jpeg"}
SITE = "org_logo_proposal"
FETCH_TOTAL_SEC = 10.0


class LogoRefused(Exception):
    """A picture that is not a logo here: `status` is the upload's answer (413 too large, 415 not PNG or JPEG, 422 unreadable), `sentence` one
    sentence that names what does not fit."""

    def __init__(self, status: int, sentence: str) -> None:
        super().__init__(sentence)
        self.status = status
        self.sentence = sentence


def judge(raw: bytes) -> Tuple[str, str]:
    """(content type, sha256) of a picture that is a logo here; LogoRefused otherwise."""
    from ..core.image_sniff import sniff_image_format
    if len(raw) > MAX_BYTES:
        raise LogoRefused(413, f"A logo is at most {MAX_BYTES // 1024} KB")
    fmt = sniff_image_format(raw[:64]) if raw else None
    if fmt not in TYPES:
        raise LogoRefused(415, f"A logo is a PNG or a JPEG (this file reads as {fmt or 'neither'})")
    return TYPES[fmt], hashlib.sha256(raw).hexdigest()


async def current(db: Any, org_id: str) -> Optional[Dict[str, Any]]:
    """The logo shown now for the organization: {content_type, data, sha256, size}, or None."""
    from sqlalchemy import select
    from ..models import OrganizationLogo
    row = (await db.execute(select(OrganizationLogo).where(OrganizationLogo.organization_id == org_id))).scalar_one_or_none()
    if row is None:
        return None
    return {"content_type": row.content_type, "data": bytes(row.data), "sha256": row.sha256, "size": int(row.size)}


async def write(db: Any, org_id: str, raw: bytes, content_type: str, digest: str) -> None:
    """Make `raw` the organization's logo (it replaces any earlier one) and move the agents' cards. No commit."""
    from sqlalchemy import select
    from ..models import OrganizationLogo
    from .org_mark import touch_org_cards_no_commit
    row = (await db.execute(select(OrganizationLogo).where(OrganizationLogo.organization_id == org_id))).scalar_one_or_none()
    if row is None:
        db.add(OrganizationLogo(organization_id=org_id, content_type=content_type, data=raw, sha256=digest, size=len(raw)))
    else:
        row.content_type, row.data, row.sha256, row.size = content_type, raw, digest, len(raw)
    await db.flush()
    await touch_org_cards_no_commit(db, org_id)


async def remove(db: Any, org_id: str) -> bool:
    """Take the organization's logo away; the agents' cards move when there was one. No commit. True when a logo was removed."""
    from sqlalchemy import text
    from .org_mark import touch_org_cards_no_commit
    n = (await db.execute(text("DELETE FROM organization_logos WHERE organization_id = :o"), {"o": str(org_id)})).rowcount or 0
    if n:
        await touch_org_cards_no_commit(db, org_id)
    return bool(n)


async def _fetch(url: str, inner: Optional[httpx.AsyncBaseTransport]) -> bytes:
    from ..core.outbound_guard import guarded_client
    async with guarded_client(SITE, inner=inner, timeout=FETCH_TOTAL_SEC, verify=True) as client:
        request = client.build_request("GET", url, headers={"Accept": "image/png, image/jpeg"})
        response = await client.send(request, stream=True)
        try:
            if response.is_redirect:
                raise LogoRefused(422, "the logo_url answers with a redirect: name the picture's own address (logo_url)")
            if response.status_code != 200:
                raise LogoRefused(422, f"the logo_url answers {response.status_code}, not the picture (logo_url)")
            # which codings are asked for and unpacked, under what budget, is the peer reader's rule (core/peer_reader, 90-SM C18):
            # gzip and deflate arrive unpacked, any other coding is refused before this; the size below counts the unpacked bytes
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_BYTES:
                raise LogoRefused(422, f"the picture at the logo_url is over {MAX_BYTES // 1024} KB (logo_url)")
            body = bytearray()
            async for chunk in response.aiter_raw():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise LogoRefused(422, f"the picture at the logo_url is over {MAX_BYTES // 1024} KB (logo_url)")
            return bytes(body)
        finally:
            await response.aclose()


async def fetch_proposed(url: str, *, inner: Optional[httpx.AsyncBaseTransport] = None) -> bytes:
    """The bytes at a proposal's logo_url, read once through the outbound guard; LogoRefused(422, one sentence) when they cannot be read.
    `inner` is the connection layer under the guard (the tests' transport); the guard decides the destination either way."""
    from ..core.outbound_guard import OutboundRefused
    try:
        return await asyncio.wait_for(_fetch(url, inner), FETCH_TOTAL_SEC)
    except LogoRefused:
        raise
    except OutboundRefused:
        raise LogoRefused(422, "the logo_url points at an address this registry does not fetch from (logo_url)")
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise LogoRefused(422, f"the picture at the logo_url did not arrive within {int(FETCH_TOTAL_SEC)} seconds (logo_url)")
    except httpx.HTTPError:
        raise LogoRefused(422, "the picture at the logo_url could not be read (logo_url)")
