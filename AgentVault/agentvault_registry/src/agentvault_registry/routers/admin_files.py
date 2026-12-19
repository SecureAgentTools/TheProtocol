"""V0686 86-FX: Administration > Files, read-only (services/admin_files.py).

    GET /api/v1/admin/files            every file uploaded to this registry: filtered, sorted, paged
    GET /api/v1/admin/files/summary    totals per kind, bytes on disk against the rows, top uploaders, use per day, quota use,
                                       and the tree (kind, uploader, room or organization)

The platform admin flag (admin_platform): storage, capacity and quotas are the platform's to watch, as the developer quota
routes and the registry's capacity reads are. The support flag answers tickets and does not browse every member's files; the
enforcement flag acts on reports, not on an inventory. Every read writes the admin audit row (`admin.files.list`,
`admin.files.summary`): who read, from where (the address the registry's own edge saw, core/client_ip), and what was asked. A
read refused for its filters (a kind, state, sort, order or place it does not take, a date that is not one, a number out of its
range, a text longer than its limit) or one that failed writes the same row with the outcome `failure` and why: every bound is
the service's own, so a refusal reaches the handler. Two refusals write no row, as on every admin route: a caller without the
flag, refused before the read starts, and a value the framework cannot read as its type (a limit, offset or size that is not a
whole number, a tree that is not true or false), refused before the handler runs. Nothing here changes a store or reads a chat
file's content.
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models, security
from ..core.client_ip import effective_client_ip
from ..database import get_db
from ..services import admin_files as af
from ..services.admin_audit import log_admin_action

router = APIRouter(prefix="/admin/files")


def _split(values: Optional[List[str]]) -> List[str]:
    """`?kind=chat&kind=bundle` and `?kind=chat,bundle` alike."""
    return [v.strip() for raw in (values or []) for v in str(raw).split(",") if v.strip()]


_ASKED_TEXT = 300      # characters of an asked value the audit row keeps
_ASKED_VALUES = 20     # values of a repeated filter the audit row keeps


def _clip(value):
    """An asked value as the audit row keeps it: a text up to 300 characters and a list up to 20 values, each saying what it
    left out (a refused read's filters are the caller's own, whatever their length)."""
    if isinstance(value, str):
        return value if len(value) <= _ASKED_TEXT else f"{value[:_ASKED_TEXT]}... ({len(value)} characters)"
    if isinstance(value, list):
        kept = [_clip(v) for v in value[:_ASKED_VALUES]]
        return kept + ([f"... ({len(value)} values)"] if len(value) > _ASKED_VALUES else [])
    return value


async def _failed(db: AsyncSession, request: Request, actor_id: str, action: str, asked: dict, why: str) -> None:
    """The audit row of a read that did not answer: what was asked and why it stopped. The session is rolled back first, so a
    database error inside the read does not keep the row from being written. The rollback expires every row the session
    loaded, the caller's own developer row too, so the handler reads its id before the read and passes it here."""
    try:
        await db.rollback()
    except Exception:  # noqa: BLE001 - the row is still attempted (the writer itself never raises)
        pass
    await log_admin_action(db, action=action, actor_id=actor_id, actor_ip=effective_client_ip(request), target_type="files",
                           outcome="failure", severity="warning", details={"asked": {k: _clip(v) for k, v in asked.items()}},
                           error_message=why[:300])


@router.get("", summary="Every file uploaded to this registry, with its uploader and its place (admin, platform)")
async def list_registry_files(
    request: Request,
    kind: Optional[List[str]] = Query(None, description="chat, org_logo, room_logo, bundle, card_image (repeat or comma-separate)"),
    state: Optional[List[str]] = Query(None, description="stored, removed, kept_on_host, relayed (repeat or comma-separate)"),
    uploader: Optional[str] = Query(None, description="An uploader key: dev:<id>, agt:<did>, host:<host>, a remote address, "
                                                       "or none (nobody recorded); at most 300 characters"),
    place: Optional[str] = Query(None, description="conv:<conversation id>, org:<organization id>, card or none; at most 300 "
                                                    "characters"),
    type: Optional[str] = Query(None, description="The start of the file type, e.g. image/ or application/pdf; at most 120 "
                                                   "characters"),
    size_min: Optional[int] = Query(None, description="At least this many bytes (0 or more)"),
    size_max: Optional[int] = Query(None, description="At most this many bytes (0 or more)"),
    since: Optional[str] = Query(None, description="Created at or after (ISO 8601, at most 40 characters)"),
    until: Optional[str] = Query(None, description="Created before (ISO 8601, at most 40 characters)"),
    q: Optional[str] = Query(None, description="Search: name, sha256 or id prefix, uploader name, email or DID, room or "
                                                "organization; at most 200 characters"),
    sort: str = Query("created", description="created, size, name or kind"),
    order: str = Query("desc", description="asc or desc"),
    limit: int = Query(50, description=f"1 to {af.MAX_LIMIT}"),
    offset: int = Query(0, description="0 or more"),
    current_developer: models.Developer = Security(security.require_admin_flag("admin_platform")),
    db: AsyncSession = Depends(get_db),
):
    """Every file, newest first by default. Each row: kind, name, type, size, sha256, created; the uploader (a developer: id,
    name, email; an agent: DID, name, its developer; a member of another registry; the room's host for a fetched copy); where it
    lives (the conversation and its title, the organization, the room, the registry card); its state (stored, removed, kept on
    its host, a relayed copy); whether its bytes are on disk (a logo and a card image are held in their row). The order always
    ends in (kind, id), so pages never overlap. A chat file's content stays readable only by the people of its room."""
    actor_id = str(current_developer.id)  # before the read: a rollback in _failed expires the row the gate loaded
    asked = {k: v for k, v in (("kind", _split(kind)), ("state", _split(state)), ("uploader", uploader), ("place", place),
                               ("type", type), ("size_min", size_min), ("size_max", size_max), ("since", since),
                               ("until", until), ("q", q), ("sort", sort), ("order", order), ("limit", limit),
                               ("offset", offset)) if v not in (None, "", [])}
    try:
        out = await af.list_files(db, kinds=_split(kind), states=_split(state), uploader=uploader, place=place,
                                  type_prefix=type, size_min=size_min, size_max=size_max, since=since, until=until, q=q,
                                  sort=sort, order=order, limit=limit, offset=offset)
    except af.FilesQueryError as e:
        await _failed(db, request, actor_id, "files.list", asked, str(e))
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        await _failed(db, request, actor_id, "files.list", asked, e.__class__.__name__)  # `type` is a filter here
        raise
    await log_admin_action(
        db, action="files.list", actor_id=actor_id, actor_ip=effective_client_ip(request), target_type="files",
        details={"filters": out["filters"], "sort": out["sort"], "order": out["order"], "limit": out["limit"],
                 "offset": out["offset"], "returned": len(out["items"]), "total": out["total"]})
    return out


@router.get("/summary", summary="Storage and use of every file uploaded to this registry (admin, platform)")
async def registry_files_summary(
    request: Request,
    tree: bool = Query(True, description="With the tree the explorer walks (up to 1000 groups); false leaves it out"),
    current_developer: models.Developer = Security(security.require_admin_flag("admin_platform")),
    db: AsyncSession = Depends(get_db),
):
    """Totals per kind and state; bytes on disk against bytes in the rows, with the orphans named either way (a file no row
    names, a row whose file is gone) and what the bundle cleaner set aside; the top uploaders by bytes and by count; use per
    day for 30 days; each uploader's use against the daily chat quota (CHAT_MEDIA_DAILY_FILES, CHAT_MEDIA_DAILY_BYTES) and
    each developer's against the bundle quota; and the tree the explorer walks (kind, then uploader, then room or
    organization). The bytes the registry holds leave out removed files (their bytes are gone; their rows stay)."""
    actor_id = str(current_developer.id)  # before the read: a rollback in _failed expires the row the gate loaded
    try:
        out = await af.summary(db, tree=tree)
    except Exception as e:
        await _failed(db, request, actor_id, "files.summary", {"tree": tree}, e.__class__.__name__)
        raise
    await log_admin_action(
        db, action="files.summary", actor_id=actor_id, actor_ip=effective_client_ip(request), target_type="files",
        details={"files": out["totals"]["files"], "bytes": out["totals"]["bytes"], "tree": tree})
    return out
