"""V0686 86-FX: Administration > Files, every file uploaded to this registry, read-only (routers/admin_files.py).

Five stores hold the files people and agents put here, each read where it lives:

  chat        chat_attachments (services/chat_media.py): a member's upload; a member's file its home relayed into a room hosted here
              (uploader `<handle>@<home>`); a copy fetched from a room's host (uploader `host:<host>`, services/chat_room_files.py).
              The bytes are a file under CHAT_MEDIA_ROOT, one per row; a removed file keeps its row (deleted_at) without its bytes.
              chat_file_fetches is the host's log of the copies' fetches, counted here per file.
  org_logo    organization_logos (routers/organizations.py): the bytes in the row. The upload writes an `org.logo` audit row naming
              who uploaded it (security_audit_logs), read here beside the row's time.
  room_logo   chat_room_logos (services/chat_rooms.set_room_logo): the bytes in the row; who uploaded it is the room's latest
              `room.set_logo` line.
  bundle      agent_bundles (routers/bundles.py, services/bundles/storage.py): a .tpb under BUNDLE_STORAGE_DIR, made from a
              developer's agents. A restore from an uploaded file keeps nothing: its bytes are restored in memory, no row.
  card_image  registry_card_assets (routers/admin_registry_card.py): the card's icon and avatar (cached under the static folder) and
              the regulator binding document; the bytes in the row.

Nothing here writes a store or reads a chat file's content: the list and the summary read rows, names and sizes, and whether a
file exists on disk. A chat file stays readable only by the people of its room.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import stat
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from .org_policy import sql_listed_public

KINDS = ("chat", "org_logo", "room_logo", "bundle", "card_image")
STATES = ("stored", "removed", "kept_on_host", "relayed")
SORTS = ("created", "size", "name", "kind")
MAX_LIMIT = 200
# Each filter's bounds are checked here, not in the route's parameters, so a refusal reaches the route and writes its audit row
TEXT_LIMITS = {"uploader": 300, "place": 300, "type": 120, "since": 40, "until": 40, "q": 200}
NUMBER_MAX = 2 ** 63 - 1    # the largest size or offset the database compares (a bigint)
SCAN_CAP = 200_000          # entries (folders and files) a disk walk reads before it stops and says so
ORPHANS_NAMED = 50          # orphans named each way (the counts and bytes cover all of them)
TREE_CAP = 1000             # groups in the tree (the rest are counted, never dropped silently)
TOP_N = 10
QUOTA_ROWS = 100
DAYS = 30
# The bundle quota a developer without a developer_quotas row has (migration 0075's defaults, read the same way by
# routers/bundles_admin.get_dev_quota).
BUNDLE_QUOTA_DEFAULTS = {"max_bundle_count": 100, "max_bundle_total_bytes": 1073741824,
                         "max_individual_bundle_bytes": 104857600, "bundle_create_rate_per_day": 10}
BUNDLE_MIME = "application/x-theprotocol-bundle"
REGULATOR_PATH = "/.well-known/theprotocol-regulator.json"


class FilesQueryError(ValueError):
    """A filter or sort this read does not take (the route answers 422 with its words)."""


# ── the one read every list, count and summary starts from ───────────────────────────────────────────────────────────────
# Whether an organization's public page shows it: active, and listed in public (services/org_policy.listed_public).
_O_LISTED = "(COALESCE(o.is_active, false) AND COALESCE(" + sql_listed_public("o") + ", false))"

# One row per stored file, the same columns for every kind. (kind, id) is unique: each store's primary key.
# _F alone is the light read (the counts need no names); _FILES adds the uploader's, the room's and the organization's.
_F = """
f AS (
  SELECT 'chat'::text AS kind, a.id::text AS id, a.filename::text AS name, a.mime::text AS mime, a.bytes::bigint AS size,
         a.sha256::text AS sha256, a.created_at AS created, a.deleted_at AS removed_at, a.uploader_key::text AS uploader_key,
         a.conversation_id::text AS conversation_id, cc.org_id::text AS organization_id,
         CASE WHEN a.deleted_at IS NOT NULL THEN 'removed'
              WHEN a.uploader_key LIKE 'host:%' OR a.uploader_key LIKE 'rem:%' OR strpos(a.uploader_key, '@') > 0 THEN 'relayed'
              WHEN cc.host_registry IS NULL AND COALESCE(cc.files_stay_on_host, false) THEN 'kept_on_host'
              ELSE 'stored' END AS state,
         'disk'::text AS storage, a.storage_path::text AS locator, NULL::bigint AS stored_bytes, NULL::text AS subtype,
         NULL::text AS about_did, NULL::text AS visibility
  FROM chat_attachments a LEFT JOIN conversations cc ON cc.id = a.conversation_id
  UNION ALL
  SELECT 'org_logo', l.organization_id::text, 'logo', l.content_type::text, l.size::bigint, l.sha256::text, l.updated_at, NULL,
         CASE WHEN au.actor_type = 'agent' AND au.actor_id IS NOT NULL THEN 'agt:' || lower(au.actor_id)
              WHEN au.actor_type = 'developer' AND au.actor_id ~ '^[0-9]{1,9}$' THEN 'dev:' || au.actor_id END,
         NULL, l.organization_id::text, 'stored', 'database', NULL, octet_length(l.data)::bigint, NULL, NULL, NULL
  FROM organization_logos l
  LEFT JOIN LATERAL (
      SELECT s.actor_type, s.actor_id FROM security_audit_logs s
      WHERE s.action = 'org.logo' AND s.target_id = l.organization_id::text
        AND s."timestamp" BETWEEN (l.updated_at AT TIME ZONE 'UTC') - interval '2 minutes'
                              AND (l.updated_at AT TIME ZONE 'UTC') + interval '10 minutes'
      ORDER BY (strpos(COALESCE(s.details, ''), l.sha256) > 0) DESC,
               abs(extract(epoch FROM (s."timestamp" - (l.updated_at AT TIME ZONE 'UTC')))) ASC
      LIMIT 1) au ON true
  UNION ALL
  SELECT 'room_logo', r.conversation_id::text, 'logo', r.content_type::text, r.size::bigint, r.sha256::text, r.updated_at, NULL,
         sm.by, r.conversation_id::text, rc.org_id::text, 'stored', 'database', NULL, octet_length(r.data)::bigint, NULL, NULL, NULL
  FROM chat_room_logos r LEFT JOIN conversations rc ON rc.id = r.conversation_id
  LEFT JOIN LATERAL (
      SELECT m.card ->> 'by' AS by FROM chat_messages m
      WHERE m.conversation_id = r.conversation_id AND m.kind = 'system' AND m.body = 'room.set_logo'
      ORDER BY m.seq DESC LIMIT 1) sm ON true
  UNION ALL
  SELECT 'bundle', b.id::text, b.name::text, '""" + BUNDLE_MIME + """', b.bundle_size_bytes::bigint, b.bundle_sha256::text,
         b.created_at, NULL, CASE WHEN b.source_dev_id IS NOT NULL THEN 'dev:' || b.source_dev_id::text END,
         NULL, b.source_org_id::text, 'stored', 'disk', b.storage_key::text, NULL, b.bundle_kind::text, b.source_did::text,
         b.visibility::text
  FROM agent_bundles b
  UNION ALL
  SELECT 'card_image', k.kind::text, k.kind || '.' || k.ext, k.mime::text, k.size_bytes::bigint, k.sha256::text, k.updated_at,
         NULL, CASE WHEN k.updated_by IS NOT NULL THEN 'dev:' || k.updated_by::text END, NULL, NULL, 'stored', 'database', NULL,
         octet_length(k.content)::bigint, k.kind::text, NULL, NULL
  FROM registry_card_assets k
)"""
_FILES = _F + """,
g AS (
  SELECT f.*,
         CASE WHEN f.uploader_key ~ '^dev:[0-9]{1,9}$' THEN substr(f.uploader_key, 5)::int END AS up_dev_id,
         CASE WHEN f.uploader_key LIKE 'agt:%' AND strpos(f.uploader_key, '@') = 0 THEN lower(substr(f.uploader_key, 5)) END
             AS up_agent_did
  FROM f
),
dids AS (
  SELECT up_agent_did AS did_l FROM g WHERE up_agent_did IS NOT NULL
  UNION SELECT lower(about_did) FROM g WHERE about_did IS NOT NULL
),
names AS (
  SELECT DISTINCT ON (lower(agent_did)) lower(agent_did) AS did_l, name
  FROM agent_cards WHERE agent_did IS NOT NULL AND lower(agent_did) IN (SELECT did_l FROM dids)
  ORDER BY lower(agent_did), is_active DESC, updated_at DESC NULLS LAST
),
agl AS (
  SELECT DISTINCT ON (lower(did)) lower(did) AS did_l, did, creator_developer_id
  FROM agents WHERE lower(did) IN (SELECT did_l FROM dids)
  ORDER BY lower(did), (did = lower(did)) DESC, did
),
j AS (
  SELECT g.kind, g.id, g.name, g.mime, g.size, g.sha256, g.created, g.removed_at, g.uploader_key, g.conversation_id,
         g.organization_id, g.state, g.storage, g.locator, g.stored_bytes, g.subtype, g.about_did, g.visibility,
         d.id AS d_id, d.name AS d_name, d.email AS d_email,
         ag.did AS a_did, an.name AS a_name, ad.id AS ad_id, ad.name AS ad_name, ad.email AS ad_email,
         c.title AS c_title, c.kind AS c_kind, c.host_registry AS c_host,
         o.name AS o_name, o.slug AS o_slug, """ + _O_LISTED + """ AS o_listed, bn.name AS about_name
  FROM g
  LEFT JOIN developers d ON d.id = g.up_dev_id
  LEFT JOIN agl ag ON ag.did_l = g.up_agent_did
  LEFT JOIN developers ad ON ad.id = ag.creator_developer_id
  LEFT JOIN names an ON an.did_l = g.up_agent_did
  LEFT JOIN names bn ON bn.did_l = lower(g.about_did)
  LEFT JOIN conversations c ON c.id = g.conversation_id
  LEFT JOIN organizations o ON o.id = g.organization_id
)
"""

_SORT_SQL = {
    "created": "j.created {d}, j.kind {d}, j.id {d}",
    "size": "j.size {d}, j.kind {d}, j.id {d}",
    "name": "lower(j.name) {d}, j.kind {d}, j.id {d}",
    "kind": "j.kind {d}, j.created {d}, j.id {d}",
}


def _like(value: str) -> str:
    """A user's text as a LIKE fragment matched literally (its % and _ are not wildcards)."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _text(name: str, value: Any) -> str:
    """A text filter, trimmed, within its limit (TEXT_LIMITS)."""
    out = str(value).strip()
    if len(out) > TEXT_LIMITS[name]:
        raise FilesQueryError(f"{name} is at most {TEXT_LIMITS[name]} characters")
    return out


def _when(value: Any, name: str) -> Optional[dt.datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, dt.datetime):
        out = value
    else:
        text = _text(name, value)
        try:
            out = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise FilesQueryError(f"{name} is a date or a time (ISO 8601), not {text[:40]!r}")
    return out if out.tzinfo else out.replace(tzinfo=dt.timezone.utc)


def _where(*, kinds: Optional[Iterable[str]] = None, states: Optional[Iterable[str]] = None, uploader: Optional[str] = None,
           place: Optional[str] = None, type_prefix: Optional[str] = None, size_min: Optional[int] = None,
           size_max: Optional[int] = None, since: Any = None, until: Any = None, q: Optional[str] = None
           ) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    """(the WHERE clause over j, its parameters, the filters as applied: echoed by the list so a reader sees what was asked)."""
    clauses: List[str] = []
    params: Dict[str, Any] = {}
    applied: Dict[str, Any] = {}
    ks = [k for k in (kinds or []) if k]
    bad = [k for k in ks if k not in KINDS]
    if bad:
        raise FilesQueryError(f"kind is one of {', '.join(KINDS)} (not {bad[0][:40]!r})")
    if ks:
        clauses.append("j.kind = ANY(:kinds)")
        params["kinds"] = applied["kind"] = sorted(set(ks))
    ss = [s for s in (states or []) if s]
    bad = [s for s in ss if s not in STATES]
    if bad:
        raise FilesQueryError(f"state is one of {', '.join(STATES)} (not {bad[0][:40]!r})")
    if ss:
        clauses.append("j.state = ANY(:states)")
        params["states"] = applied["state"] = sorted(set(ss))
    if uploader:
        u = _text("uploader", uploader)
        if u == "none":
            clauses.append("j.uploader_key IS NULL")
        else:
            if u.startswith("agt:") and "@" not in u:
                u = u.lower()
            clauses.append("j.uploader_key = :uploader")
            params["uploader"] = u
        applied["uploader"] = u
    if place:
        p = _text("place", place)
        if p.startswith("conv:") and len(p) > 5:
            clauses.append("j.conversation_id = :place_id")
            params["place_id"] = p[5:]
        elif p.startswith("org:") and len(p) > 4:
            clauses.append("j.organization_id = :place_id")
            params["place_id"] = p[4:]
        elif p == "card":
            clauses.append("j.kind = 'card_image'")
        elif p == "none":
            clauses.append("j.conversation_id IS NULL AND j.organization_id IS NULL AND j.kind <> 'card_image'")
        else:
            raise FilesQueryError("place is conv:<conversation id>, org:<organization id>, card or none")
        applied["place"] = p
    if type_prefix:
        t = _text("type", type_prefix).lower()
        clauses.append("lower(j.mime) LIKE :type_prefix ESCAPE '\\'")
        params["type_prefix"] = _like(t) + "%"
        applied["type"] = t
    for name, value, op in (("size_min", size_min, ">="), ("size_max", size_max, "<=")):
        if value is None:
            continue
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise FilesQueryError(f"{name} is a number of bytes")
        if not 0 <= n <= NUMBER_MAX:
            raise FilesQueryError(f"{name} is a number of bytes, 0 to {NUMBER_MAX}")
        clauses.append(f"j.size {op} :{name}")
        params[name] = applied[name] = n
    for name, value, op in (("since", since, ">="), ("until", until, "<")):
        when = _when(value, name)
        if when is not None:
            clauses.append(f"j.created {op} :{name}")
            params[name] = when
            applied[name] = when.isoformat()
    if q:
        needle = _text("q", q)
        if needle:
            clauses.append("(j.name ILIKE :q ESCAPE '\\' OR j.sha256 ILIKE :qp ESCAPE '\\' OR j.uploader_key ILIKE :q ESCAPE '\\'"
                           " OR j.d_name ILIKE :q ESCAPE '\\' OR j.d_email ILIKE :q ESCAPE '\\' OR j.a_did ILIKE :q ESCAPE '\\'"
                           " OR j.a_name ILIKE :q ESCAPE '\\' OR j.ad_name ILIKE :q ESCAPE '\\' OR j.ad_email ILIKE :q ESCAPE '\\'"
                           " OR j.c_title ILIKE :q ESCAPE '\\' OR j.o_name ILIKE :q ESCAPE '\\'"
                           " OR j.about_name ILIKE :q ESCAPE '\\' OR j.id ILIKE :qp ESCAPE '\\')")
            params["q"] = "%" + _like(needle) + "%"
            params["qp"] = _like(needle.lower()) + "%"
            applied["q"] = needle
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params, applied


# ── the uploader, the place, the bytes ───────────────────────────────────────────────────────────────────────────────────
def _person(i: Any, name: Any, email: Any) -> Optional[Dict[str, Any]]:
    return {"id": int(i), "name": name, "email": email} if i is not None else None


def uploader_of(key: Optional[str], r: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Who uploaded a file, from its uploader key and the names the read joined (r): a developer of this registry (id, name,
    email), an agent of this registry (DID, name, its developer), a member of another registry (their address and home), the
    room's host (a copy fetched from it), or unknown (the store recorded nobody)."""
    r = r or {}
    out: Dict[str, Any] = {"key": key, "kind": "unknown", "developer": None, "agent": None, "remote": None, "host": None}
    if not key:
        return out
    if key.startswith("host:"):
        out.update(kind="host", host=key[5:])
    elif key.startswith("dev:") and "@" not in key:
        out.update(kind="developer",
                   developer=_person(r.get("d_id"), r.get("d_name"), r.get("d_email")) or {"id": _int(key[4:]), "name": None,
                                                                                             "email": None})
    elif key.startswith("agt:") and "@" not in key:
        out.update(kind="agent", agent={"did": r.get("a_did") or key[4:], "name": r.get("a_name"),
                                        "developer": _person(r.get("ad_id"), r.get("ad_name"), r.get("ad_email"))})
    else:
        raw = key[4:] if key.startswith("rem:") else key
        handle, sep, home = raw.rpartition("@")
        out.update(kind="remote", remote={"address": handle if sep else raw, "registry": home if sep else None})
    return out


def _int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return (v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)).isoformat()
    return str(v)


def _place(r: Dict[str, Any]) -> Dict[str, Any]:
    conv = None
    if r.get("conversation_id"):
        conv = {"id": r["conversation_id"], "title": r.get("c_title"), "kind": r.get("c_kind"), "host": r.get("c_host")}
    org = None
    if r.get("organization_id"):
        org = {"id": r["organization_id"], "name": r.get("o_name"), "slug": r.get("o_slug"), "listed": bool(r.get("o_listed"))}
    agent = {"did": r["about_did"], "name": r.get("about_name")} if r.get("about_did") else None
    return {"conversation": conv, "organization": org, "agent": agent, "card": r.get("kind") == "card_image"}


def chat_root() -> Path:
    from . import chat_media
    return Path(chat_media.DATA_ROOT)


def bundle_root() -> Path:
    return Path(os.environ.get("BUNDLE_STORAGE_DIR", "/app/bundle-storage"))


def _card_dir() -> Optional[Path]:
    """Where the card's icon and avatar are cached for serving (routers/admin_registry_card._icon_dir), not created here."""
    try:
        from ..main import STATIC_DIR
        from .registry_card_builder import card_asset_slug
        return Path(STATIC_DIR) / "registry-cards" / card_asset_slug()
    except Exception:  # noqa: BLE001 - a registry that cannot name the folder reports the cache as unknown
        return None


def _base(root: Path) -> Optional[str]:
    """A store's folder, resolved once for a whole read."""
    try:
        return os.path.realpath(root)
    except (OSError, ValueError):
        return None


def _resolve(path: str, folders: Optional[Dict[str, str]]) -> str:
    """os.path.realpath(path). With `folders` (one read's {folder as a row names it: the folder resolved}), each folder is
    resolved once for all the rows in it, and the last part is checked alone: a link there is resolved whole."""
    head, name = os.path.split(path)
    if folders is None or not head or name in ("", os.curdir, os.pardir):
        return os.path.realpath(path)
    real = folders.get(head)
    if real is None:
        real = folders[head] = os.path.realpath(head)
    joined = os.path.join(real, name)
    try:
        if stat.S_ISLNK(os.lstat(joined).st_mode):
            return os.path.realpath(joined)
    except FileNotFoundError:                       # nothing there: the path as named, as realpath answers it
        pass
    except OSError:
        return os.path.realpath(path)
    return joined


def _rel(base: Optional[str], raw: Optional[str], *, relative: bool, folders: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The path a row names, relative to its store's folder (`base`, resolved); None when it names nothing or a path outside
    it. A link is resolved, so a row whose path leads out of the folder is outside it."""
    if not raw or base is None:
        return None
    try:
        p = _resolve(os.path.join(base, raw) if relative else raw, folders)
    except (OSError, ValueError):
        return None
    if p == base or not p.startswith(base.rstrip(os.sep) + os.sep):
        return None
    return p[len(base.rstrip(os.sep)) + 1:]


def _is_file(path: str) -> Optional[bool]:
    """True: a regular file. False: nothing there (or not a regular file). None: the registry may not look (a permission)."""
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return None


def _on_disk(r: Dict[str, Any]) -> Optional[bool]:
    """Whether a row's bytes are on disk: None for a row that holds its bytes, and when the registry may not look."""
    if r["storage"] != "disk":
        return None
    root, relative = (chat_root(), False) if r["kind"] == "chat" else (bundle_root(), True)
    base = _base(root)
    rel = _rel(base, r.get("locator"), relative=relative)
    if rel is None:
        return False
    return _is_file(os.path.join(base, rel))


def _preview(r: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """(an address that shows the file, what may read it). A chat file's content is its room's alone: no address."""
    kind = r["kind"]
    if kind == "chat":
        return None, "room"
    if kind == "org_logo":
        from .org_mark import logo_path
        return logo_path(r["id"], r.get("sha256")), "public"
    if kind == "room_logo":
        from .chat_rooms import room_logo_path
        return room_logo_path(r["id"], r.get("sha256")), "public"
    if kind == "card_image":
        if r.get("subtype") == "regulator":
            return REGULATOR_PATH, "public"
        try:
            from .registry_card_builder import card_asset_slug
            ext = (r.get("name") or "").rpartition(".")[2] or "png"
            return f"/static/registry-cards/{card_asset_slug()}/{r['subtype']}.{ext}", "public"
        except Exception:  # noqa: BLE001
            return None, "public"
    return None, r.get("visibility") or "private"


def _row(r: Dict[str, Any]) -> Dict[str, Any]:
    preview, readable = _preview(r)
    out = {
        "uid": f"{r['kind']}:{r['id']}", "kind": r["kind"], "id": r["id"], "name": r.get("name"), "type": r.get("mime"),
        "size": int(r["size"] or 0), "sha256": r.get("sha256"), "created": _iso(r.get("created")), "state": r["state"],
        "removed_at": _iso(r.get("removed_at")), "subtype": r.get("subtype"), "storage": r["storage"],
        "on_disk": _on_disk(r), "stored_bytes": _int(r.get("stored_bytes")),
        "uploader": uploader_of(r.get("uploader_key"), r), "place": _place(r),
        "preview_url": preview, "content_readable_by": readable,
    }
    if r["kind"] == "card_image" and r.get("subtype") in ("icon", "avatar"):
        d = _card_dir()
        out["cache_on_disk"] = None if d is None else (d / (r.get("name") or "")).is_file()
    if r["kind"] == "bundle":
        out["visibility"] = r.get("visibility")
    return out


async def _fetches(db: AsyncSession, files: List[Tuple[str, Optional[str]]]) -> Dict[str, Dict[str, Any]]:
    """For chat files (id, room): how often the room's copies fetched each through its room from this registry (served,
    refused, gone) and when last."""
    pairs = {(str(i), str(c)) for i, c in files if c}
    if not pairs:
        return {}
    rows = (await db.execute(sa_text(
        "SELECT attachment_id, conversation_id, outcome, count(*), max(at) FROM chat_file_fetches "
        "WHERE conversation_id = ANY(:convs) AND attachment_id = ANY(:ids) GROUP BY attachment_id, conversation_id, outcome"),
        {"convs": sorted({c for _i, c in pairs}), "ids": sorted({i for i, _c in pairs})})).all()
    out: Dict[str, Dict[str, Any]] = {}
    for aid, conv, outcome, n, last in rows:
        if (str(aid), str(conv)) not in pairs:
            continue
        e = out.setdefault(str(aid), {"served": 0, "refused": 0, "gone": 0, "last_at": None})
        if outcome in e:
            e[outcome] = int(n)
        if last is not None and (e["last_at"] is None or _iso(last) > e["last_at"]):
            e["last_at"] = _iso(last)
    return out


# ── the list ────────────────────────────────────────────────────────────────────────────────────────────────────────────
async def list_files(db: AsyncSession, *, kinds: Optional[Iterable[str]] = None, states: Optional[Iterable[str]] = None,
                     uploader: Optional[str] = None, place: Optional[str] = None, type_prefix: Optional[str] = None,
                     size_min: Optional[int] = None, size_max: Optional[int] = None, since: Any = None, until: Any = None,
                     q: Optional[str] = None, sort: str = "created", order: str = "desc", limit: int = 50,
                     offset: int = 0) -> Dict[str, Any]:
    """Every file, newest first by default, filtered, sorted and paged. The order always ends in (kind, id), unique across the
    stores, so pages partition the result: no file on two pages, none skipped while nothing changes."""
    if sort not in SORTS:
        raise FilesQueryError(f"sort is one of {', '.join(SORTS)}")
    if order not in ("asc", "desc"):
        raise FilesQueryError("order is asc or desc")
    try:
        limit, offset = int(limit), int(offset)
    except (TypeError, ValueError):
        raise FilesQueryError("limit and offset are numbers")
    if not 1 <= limit <= MAX_LIMIT:
        raise FilesQueryError(f"limit is 1 to {MAX_LIMIT}")
    if not 0 <= offset <= NUMBER_MAX:
        raise FilesQueryError(f"offset is 0 to {NUMBER_MAX}")
    where, params, applied = _where(kinds=kinds, states=states, uploader=uploader, place=place, type_prefix=type_prefix,
                                    size_min=size_min, size_max=size_max, since=since, until=until, q=q)
    head = "WITH " + _FILES
    order_sql = _SORT_SQL[sort].format(d=order.upper())
    rows = [dict(r) for r in (await db.execute(sa_text(
        f"{head} SELECT j.*, count(*) OVER () AS fx_total, COALESCE(sum(j.size) OVER (), 0) AS fx_total_bytes FROM j{where} "
        f"ORDER BY {order_sql} LIMIT :lim OFFSET :off"), {**params, "lim": limit, "off": offset})).mappings().all()]
    if rows:
        total, total_bytes = rows[0]["fx_total"], rows[0]["fx_total_bytes"]
    elif offset:
        total, total_bytes = (await db.execute(sa_text(f"{head} SELECT count(*), COALESCE(sum(j.size), 0) FROM j{where}"),
                                               params)).one()
    else:
        total, total_bytes = 0, 0
    items = [_row(r) for r in rows]
    fetches = await _fetches(db, [(i["id"], (i["place"]["conversation"] or {}).get("id")) for i in items
                                  if i["kind"] == "chat"])
    for i in items:
        if i["kind"] == "chat":
            i["fetches"] = fetches.get(i["id"], {"served": 0, "refused": 0, "gone": 0, "last_at": None})
    nxt = offset + len(items)
    return {"items": items, "total": int(total), "total_bytes": int(total_bytes), "limit": limit, "offset": offset,
            "next_offset": nxt if nxt < int(total) else None, "sort": sort, "order": order, "filters": applied}


# ── the summary ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _scan(root: Path, skip: Tuple[str, ...] = ()) -> Dict[str, Any]:
    """Every file under a store's folder: {relative path: size}, the files under `skip` (top-level folders) counted apart,
    and whether the walk read everything (it stops after SCAN_CAP entries, folders and files alike, and says so). A link is
    never followed and is not a stored file."""
    files: Dict[str, int] = {}
    skipped = {"files": 0, "bytes": 0}
    out = {"exists": root.is_dir(), "files": files, "skipped": skipped, "complete": True, "capped": False,
           "unreadable_folders": 0, "unreadable_files": 0}
    if not out["exists"]:
        return out
    seen = 0
    folders = [(str(root.resolve()), "")]           # (a folder, its path under the store's folder)
    while folders:
        folder, rel = folders.pop()
        try:
            with os.scandir(folder) as listing:
                entries = list(listing)
        except OSError:                             # a folder the registry may not read: its files are not counted
            out["complete"] = False
            out["unreadable_folders"] += 1
            continue
        top = rel.split("/", 1)[0]
        for entry in entries:
            seen += 1
            if seen > SCAN_CAP:
                out["complete"] = False
                out["capped"] = True
                return out
            name = f"{rel}/{entry.name}" if rel else entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    folders.append((entry.path, name))
                    continue
                st = entry.stat(follow_symlinks=False)
            except FileNotFoundError:               # removed while the walk ran
                continue
            except OSError:
                out["complete"] = False
                out["unreadable_files"] += 1
                continue
            if not stat.S_ISREG(st.st_mode):        # a link or a socket is not a stored file (and a link is never followed)
                continue
            if top in skip:
                skipped["files"] += 1
                skipped["bytes"] += int(st.st_size)
                continue
            files[name] = int(st.st_size)
    return out


def _compare(scan: Dict[str, Any], rows: Dict[str, Tuple[str, int]], outside: int) -> Dict[str, Any]:
    """Bytes on disk against bytes in the rows. `rows`: {relative path: (row id, size in the row)} of the rows that should have
    a file. An orphan file is a file no such row names; a missing file is such a row whose file is not there."""
    disk = scan["files"]
    orphan = sorted(set(disk) - set(rows))
    missing = sorted(set(rows) - set(disk)) if scan["complete"] else []
    return {
        "folder_exists": scan["exists"], "scan_complete": scan["complete"],
        "scan_capped": scan.get("capped", False), "unreadable_folders": scan.get("unreadable_folders", 0),
        "unreadable_files": scan.get("unreadable_files", 0),
        "rows": len(rows), "row_bytes": sum(s for _i, s in rows.values()),
        "disk_files": len(disk), "disk_bytes": sum(disk.values()),
        "orphan_files": {"count": len(orphan), "bytes": sum(disk[p] for p in orphan), "named": orphan[:ORPHANS_NAMED]},
        "missing_files": {"count": len(missing), "bytes": sum(rows[p][1] for p in missing),
                          "named": [{"id": rows[p][0], "path": p} for p in missing[:ORPHANS_NAMED]]},
        "rows_outside_folder": outside,
    }


def _store_side(root: Path, rows: List[Tuple[Any, Any, Any]], relative: bool, skip: Tuple[str, ...] = ()) -> Dict[str, Any]:
    """One store's rows against its folder, in a worker thread: the walk and every row's path (each a few system calls)."""
    base = _base(root)
    named: Dict[str, Tuple[str, int]] = {}
    outside = 0
    folders: Dict[str, str] = {}
    for rid, raw, size in rows:
        rel = _rel(base, raw, relative=relative, folders=folders)
        if rel is None:
            outside += 1
            continue
        named[rel] = (str(rid), int(size or 0))
    scan = _scan(root, skip)
    out = _compare(scan, named, outside)
    if skip:
        out["quarantined"] = dict(scan["skipped"])  # moved aside by the bundle storage cleaner, deleted after 7 days
    return out


async def _disk_stores(db: AsyncSession) -> Dict[str, Any]:
    chat_rows = (await db.execute(sa_text(
        "SELECT id, storage_path, bytes FROM chat_attachments WHERE deleted_at IS NULL"))).all()
    bundle_rows = (await db.execute(sa_text("SELECT id, storage_key, bundle_size_bytes FROM agent_bundles"))).all()
    chat, bundle = await asyncio.gather(asyncio.to_thread(_store_side, chat_root(), list(chat_rows), False),
                                        asyncio.to_thread(_store_side, bundle_root(), list(bundle_rows), True, ("_orphans",)))
    db_rows = (await db.execute(sa_text(
        "SELECT 'org_logo', count(*), COALESCE(sum(size), 0), COALESCE(sum(octet_length(data)), 0) FROM organization_logos "
        "UNION ALL SELECT 'room_logo', count(*), COALESCE(sum(size), 0), COALESCE(sum(octet_length(data)), 0) FROM chat_room_logos "
        "UNION ALL SELECT 'card_image', count(*), COALESCE(sum(size_bytes), 0), COALESCE(sum(octet_length(content)), 0) "
        "FROM registry_card_assets"))).all()
    database = {str(k): {"rows": int(n), "row_bytes": int(rb), "stored_bytes": int(sb)} for k, n, rb, sb in db_rows}
    return {"chat": chat, "bundle": bundle, "database": database}


async def _labels(db: AsyncSession, keys: Iterable[Optional[str]]) -> Dict[str, Dict[str, Any]]:
    """The uploader block for each key (names joined the way the list joins them)."""
    want = sorted({k for k in keys if k})
    if not want:
        return {}
    dev_ids = sorted({_int(k[4:]) for k in want if k.startswith("dev:") and "@" not in k and _int(k[4:]) is not None})
    dids = sorted({k[4:].lower() for k in want if k.startswith("agt:") and "@" not in k})
    devs: Dict[int, Dict[str, Any]] = {}
    if dev_ids:
        for i, name, email in (await db.execute(sa_text("SELECT id, name, email FROM developers WHERE id = ANY(:i)"),
                                                {"i": dev_ids})).all():
            devs[int(i)] = {"d_id": i, "d_name": name, "d_email": email}
    agents: Dict[str, Dict[str, Any]] = {}
    if dids:
        for did, aname, di, dname, demail in (await db.execute(sa_text(
                "SELECT DISTINCT ON (lower(a.did)) a.did, "
                "       (SELECT c.name FROM agent_cards c WHERE lower(c.agent_did) = lower(a.did) "
                "        ORDER BY c.is_active DESC, c.updated_at DESC NULLS LAST LIMIT 1), "
                "       d.id, d.name, d.email "
                "FROM agents a LEFT JOIN developers d ON d.id = a.creator_developer_id WHERE lower(a.did) = ANY(:d) "
                "ORDER BY lower(a.did), (a.did = lower(a.did)) DESC, a.did"),
                {"d": dids})).all():
            agents[str(did).lower()] = {"a_did": did, "a_name": aname, "ad_id": di, "ad_name": dname, "ad_email": demail}
    out = {}
    for k in want:
        r: Dict[str, Any] = {}
        if k.startswith("dev:") and "@" not in k:
            r = devs.get(_int(k[4:]) or -1, {})
        elif k.startswith("agt:") and "@" not in k:
            r = agents.get(k[4:].lower(), {})
        out[k] = uploader_of(k, r)
    return out


async def summary(db: AsyncSession, *, tree: bool = True) -> Dict[str, Any]:
    """Totals per kind and state (the bytes the registry holds leave out removed files, whose bytes are gone); bytes on disk
    against bytes in the rows with the orphans named either way; the top uploaders by bytes and by count; use per day for 30
    days; each uploader's use against the daily chat quota and the bundle quota; and, unless `tree` is False, the tree (kind,
    uploader, room or organization) the explorer walks."""
    from . import chat_media
    today = dt.datetime.now(dt.timezone.utc).date()
    first = today - dt.timedelta(days=DAYS - 1)
    per_day: Dict[str, Dict[str, Any]] = {}
    for i in range(DAYS):
        day = (first + dt.timedelta(days=i)).isoformat()
        per_day[day] = {"day": day, "files": 0, "bytes": 0, "kinds": {}}
    kinds: Dict[str, Dict[str, Any]] = {k: {"files": 0, "bytes": 0, "held": {"files": 0, "bytes": 0}, "states": {}}
                                        for k in KINDS}
    held: List[Tuple[str, int, int]] = []
    unknown = (0, 0)
    for gk, gs, gu, gd, kind, state, ukey, day, n, b, nh, bh in (await db.execute(sa_text(
            "WITH " + _F + ", x AS (SELECT f.kind, f.state, f.uploader_key, f.size, "
            "CASE WHEN f.created >= :first THEN (f.created AT TIME ZONE 'UTC')::date END AS day FROM f) "
            "SELECT GROUPING(x.kind), GROUPING(x.state), GROUPING(x.uploader_key), GROUPING(x.day), "
            "x.kind, x.state, x.uploader_key, x.day, count(*), COALESCE(sum(x.size), 0), "
            "count(*) FILTER (WHERE x.state <> 'removed'), COALESCE(sum(x.size) FILTER (WHERE x.state <> 'removed'), 0) "
            "FROM x GROUP BY GROUPING SETS ((x.kind, x.state), (x.uploader_key), (x.day, x.kind))"),
            {"first": dt.datetime.combine(first, dt.time(0), tzinfo=dt.timezone.utc)})).all():
        if (gk, gs, gu, gd) == (0, 0, 1, 1):                       # per kind and state
            e = kinds[str(kind)]
            e["files"] += int(n)
            e["bytes"] += int(b)
            e["held"]["files"] += int(nh)
            e["held"]["bytes"] += int(bh)
            e["states"][str(state)] = {"files": int(n), "bytes": int(b)}
        elif (gk, gs, gu, gd) == (1, 1, 0, 1):                     # per uploader, the files not removed
            if ukey is None:
                unknown = (int(nh), int(bh))
            elif int(nh):
                held.append((str(ukey), int(nh), int(bh)))
        elif (gk, gs, gu, gd) == (0, 1, 1, 0) and day is not None:  # per day and kind, the last DAYS days
            e = per_day.get(day.isoformat() if hasattr(day, "isoformat") else str(day))
            if e is None:
                continue
            e["files"] += int(n)
            e["bytes"] += int(b)
            e["kinds"][str(kind)] = {"files": int(n), "bytes": int(b)}
    by_bytes = sorted(held, key=lambda t: (-t[2], -t[1], t[0]))[:TOP_N]
    by_count = sorted(held, key=lambda t: (-t[1], -t[2], t[0]))[:TOP_N]

    # the daily chat quota, read as services/chat_media._quota_used reads it: every row an uploader key wrote in the last 24 h
    chat_use = [(str(k), int(n), int(b)) for k, n, b in (await db.execute(sa_text(
        "SELECT uploader_key, count(*), COALESCE(sum(bytes), 0) FROM chat_attachments "
        "WHERE created_at > now() - interval '24 hours' AND uploader_key NOT LIKE 'host:%' GROUP BY uploader_key"))).all()]
    files_cap, bytes_cap = int(chat_media.DAILY_FILES), int(chat_media.DAILY_BYTES)

    def _pct(n: int, cap: int) -> Optional[float]:
        return round(100.0 * n / cap, 1) if cap > 0 else None
    chat_use.sort(key=lambda t: (-max(_pct(t[1], files_cap) or 0, _pct(t[2], bytes_cap) or 0), t[0]))

    bundle_use = (await db.execute(sa_text(
        "SELECT b.source_dev_id, count(*), COALESCE(sum(b.bundle_size_bytes), 0), COALESCE(max(b.bundle_size_bytes), 0), "
        "       count(*) FILTER (WHERE b.created_at > now() - interval '24 hours'), "
        "       q.max_bundle_count, q.max_bundle_total_bytes, q.max_individual_bundle_bytes, q.bundle_create_rate_per_day "
        "FROM agent_bundles b LEFT JOIN developer_quotas q ON q.developer_id = b.source_dev_id "
        "WHERE b.source_dev_id IS NOT NULL GROUP BY b.source_dev_id, q.developer_id"))).all()
    bundles: List[Dict[str, Any]] = []
    for dev_id, n, total, largest, day_n, mc, mt, mi, rate in bundle_use:
        quota = ({"max_bundle_count": int(mc), "max_bundle_total_bytes": int(mt), "max_individual_bundle_bytes": int(mi),
                  "bundle_create_rate_per_day": int(rate), "is_default": False} if mc is not None
                 else dict(BUNDLE_QUOTA_DEFAULTS, is_default=True))
        bundles.append({"key": f"dev:{int(dev_id)}", "bundles": int(n), "bytes": int(total), "largest": int(largest),
                        "created_24h": int(day_n), "quota": quota,
                        "count_pct": _pct(int(n), quota["max_bundle_count"]),
                        "bytes_pct": _pct(int(total), quota["max_bundle_total_bytes"])})
    bundles.sort(key=lambda e: (-max(e["count_pct"] or 0, e["bytes_pct"] or 0), e["key"]))

    groups: List[Any] = []
    groups_total = 0
    if tree:
        groups = (await db.execute(sa_text(
            "WITH " + _F + ", grp AS (SELECT f.kind, f.uploader_key, f.conversation_id, f.organization_id, count(*) AS n, "
            "COALESCE(sum(f.size), 0) AS b, max(f.created) AS last, count(*) OVER () AS groups_total FROM f "
            "GROUP BY f.kind, f.uploader_key, f.conversation_id, f.organization_id "
            "ORDER BY 6 DESC, 5 DESC, 1, 2 NULLS LAST, 3 NULLS LAST, 4 NULLS LAST LIMIT :cap) "
            "SELECT grp.kind, grp.uploader_key, grp.conversation_id, grp.organization_id, c.title, c.kind, o.name, "
            + _O_LISTED + ", grp.n, grp.b, grp.last, grp.groups_total FROM grp "
            "LEFT JOIN conversations c ON c.id = grp.conversation_id LEFT JOIN organizations o ON o.id = grp.organization_id "
            "ORDER BY grp.b DESC, grp.n DESC, grp.kind, grp.uploader_key NULLS LAST, grp.conversation_id NULLS LAST, "
            "grp.organization_id NULLS LAST"), {"cap": TREE_CAP})).all()
        groups_total = int(groups[0][-1]) if groups else 0

    keys = ([k for k, _n, _b in by_bytes] + [k for k, _n, _b in by_count] + [k for k, _n, _b in chat_use[:QUOTA_ROWS]]
            + [e["key"] for e in bundles[:QUOTA_ROWS]] + [g[1] for g in groups])
    labels = await _labels(db, keys)

    def _who(k: Optional[str]) -> Dict[str, Any]:
        return labels.get(k or "") or uploader_of(k)
    nodes = []
    for kind, ukey, conv_id, org_id, c_title, c_kind, o_name, o_listed, n, b, last, _total in groups:
        if kind == "card_image":
            place = {"key": "card", "kind": "card", "label": None}
        elif conv_id:
            place = {"key": f"conv:{conv_id}", "kind": "conversation", "label": c_title, "conversation_kind": c_kind}
        elif org_id:
            place = {"key": f"org:{org_id}", "kind": "organization", "label": o_name, "listed": bool(o_listed)}
        else:
            place = {"key": "none", "kind": "none", "label": None}
        if org_id and conv_id:
            place["organization"] = {"id": org_id, "name": o_name, "listed": bool(o_listed)}
        nodes.append({"kind": str(kind), "uploader": _who(ukey), "place": place, "files": int(n), "bytes": int(b),
                     "last": _iso(last)})
    removed = {"files": sum(k["states"].get("removed", {}).get("files", 0) for k in kinds.values()),
               "bytes": sum(k["states"].get("removed", {}).get("bytes", 0) for k in kinds.values())}
    out = {
        "kinds": kinds,
        "totals": {"files": sum(k["files"] for k in kinds.values()), "bytes": sum(k["bytes"] for k in kinds.values()),
                   "held": {"files": sum(k["held"]["files"] for k in kinds.values()),
                            "bytes": sum(k["held"]["bytes"] for k in kinds.values())},
                   "removed": removed},
        "stores": await _disk_stores(db),
        "top_uploaders": {
            "by_bytes": [{"uploader": _who(k), "files": n, "bytes": b} for k, n, b in by_bytes],
            "by_count": [{"uploader": _who(k), "files": n, "bytes": b} for k, n, b in by_count],
            "unrecorded": {"files": int(unknown[0]), "bytes": int(unknown[1])},
        },
        "per_day": list(per_day.values()),
        "chat_quota": {
            "files_per_day": files_cap, "bytes_per_day": bytes_cap, "max_file_bytes": int(chat_media.MAX_BYTES),
            "uploaders": [{"uploader": _who(k), "files": n, "bytes": b, "files_pct": _pct(n, files_cap),
                           "bytes_pct": _pct(b, bytes_cap)} for k, n, b in chat_use[:QUOTA_ROWS]],
            "uploaders_total": len(chat_use),
        },
        "bundle_quota": {
            "defaults": dict(BUNDLE_QUOTA_DEFAULTS),
            "developers": [dict(e, uploader=_who(e["key"])) for e in bundles[:QUOTA_ROWS]],
            "developers_total": len(bundles),
        },
        "tree_included": bool(tree),
        "read_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    if tree:
        out.update(tree=nodes, tree_total=groups_total, tree_truncated=groups_total > len(nodes))
    return out
