"""§OURSTATE-3b — cross-registry threads: host + per-registry inbox relay.

THE SHAPE (strategy §10, D8 approved):

    creator's registry = HOST. It owns `seq`, and it is the only writer of it.
    every remote participant's HOME registry = RESIDENT. It keeps a MIRROR and
    serves its own people from it.

    send (resident) ──relay-send──▶ host ──assigns seq──▶ outbox ──deliver──▶ every resident
    read  (resident) ── from its own mirror. Always.

WHY THIS SHAPE AND NOT A SIMPLER ONE: a host outage must degrade to "cannot
send", never to "cannot read history". A design where residents read through
the host is one outage away from a person losing access to their own
correspondence, which is the property this whole program exists to avoid.

THE TWO IDEMPOTENCE HALVES, because at-least-once delivery is a promise you
keep on BOTH sides:
  * host: UNIQUE(conversation, seq, peer) on the outbox — a retry cannot
    enqueue the same delivery twice.
  * resident: UNIQUE(conversation, remote_seq) on messages — the same host
    message arriving twice lands once. The receive is a no-op, not an error,
    because a peer retrying is a peer doing the right thing.

WHAT DOES NOT FEDERATE, deliberately:
  * money. A federated thread carries the SAME closed card vocabulary, and
    every card is a door to a rail that authorizes at the registry that owns
    the money. `service-call` stays local by construction (it fires THIS
    registry's own /a2a-payment/buy with the caller's own JWT).
  * org rooms. A room's membership truth is one registry's org roster; a
    federated room would need a second registry to vouch for a roster it
    cannot read. dm only, v1.
  * authority. A remote participant row records who the HOST said is in the
    thread. It is not a foreign key and it grants nothing here.
"""
from __future__ import annotations

import asyncio
import datetime
import logging
import os
import time
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, or_, select, text as sa_text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.core import peer_reader
from agentvault_registry.core.peer_credentials import LICENCE, PartnerRefusal, is_partner, partner_refusal, peer_headers
from agentvault_registry.models import (
    ChatFederationOutbox,
    ChatMessage,
    Conversation,
    ConversationParticipant,
    PeerRegistry,
)
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import silence

logger = logging.getLogger(__name__)

# Delivery backoff: fast enough that a blip is invisible, slow enough that a
# dead peer costs nothing. Capped, and the queue is drained by ONE leader.
# V0659 (g): the first retry after 1 s (a peer's restart, a dropped keep-alive), then the old ladder
BACKOFF_SECONDS = (1, 5, 30, 120, 600, 1800, 3600)
MAX_ATTEMPTS = 12          # ~about a day of trying, then it waits for a human
ERASE_RETRY_DAYS = 90      # 90-ER: an erase goes on once a day after MAX_ATTEMPTS, this long
# V0671 71-RM3 (L-O4's finding F): the statuses a far side's own app answers and will answer again to the same envelope (a bad request, no such account
# or thread there, gone, too large, unprocessable). Named HERE and nowhere else; a delivery refused with one of them, as the peer's own JSON answer, is set
# aside at once with its reason instead of backing off to the hour step and holding every later row of its thread behind it. Anything else (a 403 a peer may
# allow later, a 429, a 5xx, a timeout, a proxy's page) is a passing failure and keeps the back-off and the order.
PERMANENT_REFUSAL_STATUSES = (400, 404, 410, 413, 422)
REFUSED_FOR_GOOD = "refused for good: "      # the start of the dead row's drop_reason (dropped_by NULL: nobody dropped it)


def permanent_refusal(detail: str) -> bool:
    """True when a delivery's failure detail ("HTTP <status>: <body>") is a permanent refusal: one of PERMANENT_REFUSAL_STATUSES whose body is the peer's own
    JSON answer (an error object or a detail), not a proxy's or a gateway's page."""
    import re as _re
    m = _re.match(r"^HTTP (\d{3}): (.*)$", str(detail or ""), _re.S)
    if not m or int(m.group(1)) not in PERMANENT_REFUSAL_STATUSES:
        return False
    body = m.group(2).lstrip()
    return body.startswith("{") and ('"detail"' in body or '"error"' in body)
DELIVER_TIMEOUT_S = 15.0
OUTBOX_BATCH = 50


class FederationOff(Exception):
    """Raised when cross-registry chat is not enabled on this registry."""


def federation_enabled() -> bool:
    """Off by default. A registry that has not opted in must not accept a
    foreign thread — an operator moderates their own house, and that starts
    with choosing to have one."""
    return os.getenv("CHAT_FEDERATION_ENABLED", "false").strip().lower() in ("1", "true", "yes")


def self_base_url() -> str:
    """This registry's PUBLIC address — the one a peer can reach us on, in the form a peer keys us by.
    §PUBLICURL: never derive it by stripping a port off the mTLS endpoint.

    §TWOAGENT V0438: a cloud operator is provisioned without PUBLIC_BASE_URL and without BASE_URL (§V0160),
    so this answered "" there: every envelope an operator sent named no host and its parent refused it
    (422), and every remote key it minted read `x@`. The order is the explicit knob, then the ONE
    request-free reader of this node's public address (`core.public_url.public_base_url_static`: BASE_URL,
    then the PUBLIC_URL every operator carries), then REGISTRY_SELF_URL. A loopback is never an answer (a
    peer cannot reach it; REGISTRY_SELF_URL is usually one), and every answer is returned in `public_form`,
    because that is the only form `peer_base_urls` accepts: an operator's PUBLIC_URL can carry its external
    mTLS port. Returns "" only when this node's public address is genuinely unknown."""
    from ..core.public_url import public_base_url_static
    for raw in (os.getenv("PUBLIC_BASE_URL"), public_base_url_static(), os.getenv("REGISTRY_SELF_URL")):
        u = str(raw or "").strip()
        if not u or "localhost" in u or "127.0.0.1" in u:
            continue
        pub = public_form(u)
        if pub:
            return pub
    return ""


def parse_remote_key(raw: str) -> Optional[Tuple[str, str]]:
    """`handle@https://reg.example` → ('handle', 'https://reg.example').

    Split on the LAST '@' so a handle can never smuggle a second address in.
    """
    s = str(raw or "").strip().lstrip("@")
    if "@" not in s:
        return None
    handle, _, base = s.rpartition("@")
    handle = handle.strip().lstrip("@")
    base = base.strip().rstrip("/")
    if not handle or not base:
        return None
    # the scheme is case-insensitive too: `HTTPS://peer` used to gain a second prefix and parse as host `https:`
    if not base.lower().startswith(("http://", "https://")):
        base = "https://" + base
    p = urlparse(base)
    if not p.netloc:
        return None
    return handle, f"{p.scheme}://{p.netloc.lower()}"


def origin(url: str) -> str:
    """A registry address as a key carries it: scheme://host[:port], lower-cased (RFC 3986 makes both
    case-insensitive), no trailing slash."""
    u = str(url or "").strip().rstrip("/")
    p = urlparse(u) if u.lower().startswith(("http://", "https://")) else None
    if p is None or not p.netloc:
        return u.lower()
    return f"{p.scheme.lower()}://{p.netloc.lower()}{p.path}"


def remote_key(handle: str, base_url: str) -> str:
    """The ONE form of a remote principal's key: `id@origin`, lower-case. §TWOAGENT G1 step 4: every comparison of a
    key is exact (blocks, participant rows, pair keys, the relay record), so two spellings of one address were two
    principals: a block typed `x@https://Peer.example` matched nothing stored as `x@https://peer.example`. Handles are
    unique regardless of case (the lower(handle) index) and DIDs are minted lower-case, so this names nobody new.

    V0670 70-C12: a remote agent goes by its bare DID on the wire (the outbox keys it `remote_key(p.agent_did, ...)`), so
    `agt:` before a DID, a LOCAL principal key's prefix (chat_service.principal_key), is not part of its address: an
    invitation typed `agt:did:x@https://peer` and the agent's own join `did:x@https://peer` name one agent."""
    h = str(handle).lstrip('@').lower()
    if h.startswith("agt:did:"):
        h = h[4:]
    return f"{h}@{origin(base_url)}"


def canonical_remote_key(key: Optional[str]) -> str:
    """V0670 70-C12: a stored or presented remote key in the ONE form (see remote_key); a key with no `@` is not a remote
    address and comes back as it was."""
    k = str(key or "")
    handle, sep, rest = k.rpartition("@")
    if not sep or not handle:
        return k
    h = handle.lower()
    if h.startswith("agt:did:"):
        h = h[4:]
    return f"{h}@{rest}"


def remote_key_forms(key: Optional[str]) -> List[str]:
    """V0670 70-C12: every form one remote principal's seat may be stored under: the one form first, then, for an agent,
    the `agt:`-prefixed form a seat written before 70-C12 can carry (no data migration: a lookup matches either, and the
    seat it finds is rewritten to the one form when it is touched)."""
    canon = canonical_remote_key(key)
    handle, sep, _ = canon.rpartition("@")
    return [canon, f"agt:{canon}"] if sep and handle.startswith("did:") else [canon]


def public_form(base: str) -> str:
    """`https://op-x.example:8443` → `https://op-x.example`.

    `peer_registries.base_url` is the FEDERATION endpoint — for several peers
    that carries `:8443`, which is mTLS-only and not where a chat delivery can
    land. The rest of this app derives the public form the same way
    (`main._topo_public_url`, `agent_locations._get_public_url`): scheme +
    hostname, port dropped. Using the SAME derivation matters more than
    inventing a third answer — three functions disagreeing about a peer's
    address is how §PUBLICURL's dead-host bug happened in the first place.
    """
    u = str(base or "").strip().rstrip("/")
    if not u:
        return ""
    # the scheme is case-insensitive (the G1 step 4 rule `origin` and `parse_remote_key` follow): `HTTPS://peer`
    # used to gain a second prefix, parse as host `https` and answer "" (a peer row so spelled was no peer)
    p = urlparse(u if u.lower().startswith(("http://", "https://")) else "https://" + u)
    if not p.hostname or "." not in p.hostname:
        return ""
    return f"{p.scheme}://{p.hostname}"


async def _active_peers(db: AsyncSession) -> Dict[str, Any]:
    """The ACTIVE peer rows with an address, keyed by its PUBLIC form; where a row of a partner network shares it, that one."""
    rows = (await db.execute(sa_text("""
        SELECT name, base_url, peer_type, licence_state FROM peer_registries
        WHERE status = 'ACTIVE' AND base_url IS NOT NULL
    """))).all()
    out: Dict[str, Any] = {}
    for row in rows:
        pub = public_form(str(row.base_url or ""))
        if pub and not is_partner(out.get(pub)):
            out[pub] = row
    return out


async def peer_base_urls(db: AsyncSession) -> Dict[str, str]:
    """Peers we may talk to, keyed by their PUBLIC base URL. A registry we do
    not hold an ACTIVE peer row for is not a peer, and cannot open threads in
    our database. V0687 87-TG: nor can a registry of a partner network: no treaty carries chat."""
    return {pub: str(row.name) for pub, row in (await _active_peers(db)).items() if not is_partner(row)}


async def assert_peer_allowed(db: AsyncSession, base_url: str) -> str:
    """A base URL must resolve to an ACTIVE peer row, or we do not speak to it.
    Refuses BY NAME so an operator can see which address was rejected."""
    peer = (await _active_peers(db)).get(base_url)
    if peer is None:
        raise cs.ChatError(
            403, f"'{base_url}' is not an active federation peer of this registry")
    refused = partner_refusal(peer, "chat")
    if refused:
        raise cs.ChatError(403, refused)
    return str(peer.name)


# ---------------------------------------------------------------------------
# HOST side — enqueue and deliver
# ---------------------------------------------------------------------------

async def local_wire_id(db: AsyncSession, ptype: str, pid: Any) -> str:
    """The id a LOCAL principal goes by on the wire: a developer by its handle, else `dev:<id>`; an agent by its DID.

    §TWOAGENT V0441: the participant list, the household join and the relayed send all said `handle or dev:<id>`, and a
    host-local developer's MESSAGE said the bare id. So a mirror held one EU developer as two principals,
    `dev:12@https://eu…` (the seat it lists, the address a block is made with) and `12@https://eu…` (every message it
    stored), and a block of the listed address matched none of that developer's messages. One function, asked by all four."""
    if ptype == "developer":
        row = (await db.execute(sa_text("SELECT handle FROM developers WHERE id = :d"), {"d": int(pid)})).first()
        return row[0] if row and row[0] else f"dev:{int(pid)}"
    return str(pid)


async def registry_display_names(db: AsyncSession, origins: List[str]) -> Dict[str, str]:
    """origin -> the name a person reads for that registry: the registry_name on its signed, cached registry card (the
    name that registry gives itself: chat_service._registry_display_name derives this registry's own name the way the
    card builder derives registry_name, so both sides of a thread spell a registry alike), else the card's display
    name, else the peer row's name. An origin with no peer row answers its host name (§TWOAGENT V0441, the hosting
    line: the row names are slugs such as `eu`; the card says `EU`)."""
    want = {origin(o) for o in origins if o}
    out: Dict[str, str] = {}
    if not want:
        return out
    rows = (await db.execute(sa_text("""
        SELECT name, base_url, cached_registry_card, card_signature_verified FROM peer_registries
        WHERE base_url IS NOT NULL ORDER BY (UPPER(COALESCE(status, '')) = 'ACTIVE') DESC, name
    """))).all()
    for name, base, card, verified in rows:
        o = origin(public_form(str(base or "")))
        if o not in want or o in out:
            continue
        ident = card.get("identity") if isinstance(card, dict) and isinstance(card.get("identity"), dict) else {}
        shown = (ident.get("registry_name") or ident.get("display_name")) if verified else None
        out[o] = str(shown or name or urlparse(o).hostname or o)
    for o in want:
        out.setdefault(o, urlparse(o).hostname or o)
    return out


def envelope_sender(msg: ChatMessage, sender_display: str, wire_id: Optional[str] = None) -> dict:
    """§TWOAGENT G1 (2026-09-23): a sender is stated with the registry that vouches for IT. A message this host stored
    from a RESIDENT (relay-send: `sender_ptype='remote'`, `sender_id='handle@https://their.registry'`) used to go out
    stamped with the HOST's registry around the full key, so its own home mirrored it back as `handle@B@A`: a stranger
    wearing its own developer's name, and for an agent that answers automatically, a message loop.
    §TWOAGENT V0441: a LOCAL sender goes by `wire_id` (local_wire_id, the id its seat is listed under) when the caller
    has it; without it, the stored id as before."""
    if msg.sender_ptype == "remote":
        parsed = parse_remote_key(msg.sender_id or "")
        if parsed:
            return {"ptype": "remote", "id": parsed[0], "display_name": sender_display, "registry": parsed[1]}
    return {"ptype": msg.sender_ptype, "id": wire_id or msg.sender_id, "display_name": sender_display,
            # A sender is always stated with the registry that vouches for it; a bare id from another house means
            # nothing.
            "registry": self_base_url()}


def _host_logo(value: Any, host: str) -> Optional[str]:
    """V0670 70-C6: a room's logo as its host states it, kept by a copy only when it is an https address on the host's own
    origin (the host serves its rooms' logos and its organizations' from there), so a host cannot make its copies' members
    load an image from a third party. Anything else is no logo."""
    v = str(value or "").strip()
    if not v or len(v) > 500 or not v.lower().startswith("https://"):
        return None
    p = urlparse(v)
    if not p.netloc or any(c.isspace() for c in v) or origin(f"{p.scheme}://{p.netloc}") != origin(urlparse(host)._replace(path="").geturl()):
        return None
    return v


def message_envelope(conv: Conversation, msg: ChatMessage, sender_display: str,
                     participants: List[dict], sender_wire_id: Optional[str] = None,
                     owner_key: Optional[str] = None, logo: Optional[str] = None, window: Optional[int] = None) -> dict:
    """The wire format. Deliberately flat and self-describing: a resident must
    be able to mirror a thread it has never seen from a single delivery.
    Batch B P2: a room's head (topic, join rule) and its owner developer's wire key ride on every delivery, so a mirror
    follows the host's word (its head went stale after a change)."""
    conversation = {
        "id": conv.id,
        "kind": conv.kind,
        "title": conv.title,
        "participants": participants,
    }
    if conv.kind == "room":
        conversation.update(topic=conv.topic, join_rule=conv.join_rule, owner_key=owner_key,
                            agent_mtls_required=bool(getattr(conv, "agent_mtls_required", False)),   # Batch B P4
                            files_stay_on_host=bool(getattr(conv, "files_stay_on_host", False)),     # V0674 74-AT: a copy then never fetches a file
                            no_secrets=bool(getattr(conv, "no_secrets", False)),     # V0678 77-L7: a copy shows its host's rule
                            logo=logo,   # V0670 70-C6: the logo the host shows, on its own origin (None: none)
                            pack_retention_hours=window)   # V0673 73-P3: the window the owning organization's ENFORCED pack puts on the room (None: none)
    return {
        "v": 1,
        "host_registry": self_base_url(),
        "conversation": conversation,
        "message": {
            "id": msg.id,
            "seq": int(msg.seq),
            "kind": msg.kind,
            "body": msg.body,
            "card": msg.card,
            "client_ref": msg.client_ref,
            "sender": envelope_sender(msg, sender_display, sender_wire_id),
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
        },
    }


async def participant_wire(db: AsyncSession, conv: Conversation) -> List[dict]:
    """Participants as the wire states them: local ones become
    `handle@thisregistry` when they have a handle, remote ones pass through."""
    rows = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id))).scalars().all()
    base = self_base_url()
    # Batch B P2: each member's display name and role ride along, so every copy names its members and knows its operators
    names = await cs.display_names(db, [cs.part_key(p) for p in rows if p.ptype in ("developer", "agent")])
    # V0670 70-C9: each local developer's own home statement; a remote seat's is what its home stated to this host
    mine = await developers_stated_identity(db, [p.developer_id for p in rows if p.ptype == "developer"])
    out: List[dict] = []
    for p in rows:
        if p.ptype == "remote":
            seat = {"ptype": "remote", "key": p.remote_key, "state": p.state, "role": cs.role_read(p.state, getattr(p, "role", None)),
                    "name": getattr(p, "display_name", None)}
            if getattr(p, "remote_identity", None):
                seat["identity"] = p.remote_identity
            out.append(seat)
            continue
        if p.ptype == "developer":
            key = remote_key(await local_wire_id(db, "developer", p.developer_id), base)
        else:
            key = remote_key(p.agent_did, base)
        # V0690 90-RM: a veiled seat travels as any invitation that waits
        state, role = ("pending", "invited") if getattr(p, "veiled", False) else (p.state, cs.role_read(p.state, getattr(p, "role", None)))
        seat = {"ptype": "remote", "key": key, "state": state, "role": role, "name": names.get(cs.part_key(p))}
        if p.ptype == "developer" and mine.get(int(p.developer_id)):
            seat["identity"] = mine[int(p.developer_id)]
        out.append(seat)
    return out


async def developers_stated_identity(db: AsyncSession, developer_ids: List[int]) -> Dict[int, dict]:
    """V0670 70-C9: THIS registry's statement of its own developers' public identity ({developer id: block}, the public flare fields of the row); a developer
    with no flare states nothing."""
    ids = sorted({int(i) for i in developer_ids if i is not None})
    if not ids:
        return {}
    from agentvault_registry.models import Developer
    from agentvault_registry.services import chat_remote_identity as rid
    out: Dict[int, dict] = {}
    try:
        rows = (await db.execute(select(Developer).where(Developer.id.in_(ids)))).scalars().all()
        for d in rows:
            block = rid.stated_by_home(d)
            if block:
                out[int(d.id)] = block
    except Exception as e:  # noqa: BLE001 — a face is a label: a failed read states nothing, it never costs a line, a join or a delivery
        logger.debug("[CHATFED] the stated identities of %s were not read: %s", ids, type(e).__name__)
        return {}
    return out


async def stated_identity_of_sender(db: AsyncSession, sender_key: str) -> Optional[dict]:
    """V0670 70-C9: the identity this registry states for the person whose wire key (handle@this registry) wrote a relayed line; None for an agent (drawn from its
    card) or a key that is none of ours."""
    parsed = parse_remote_key(sender_key or "")
    if not parsed or parsed[0].lower().startswith("did:"):
        return None
    try:
        dev = await _resolve_local_developer(db, parsed[0])
    except Exception as e:  # noqa: BLE001 — a label: a failed lookup states nothing and never stops the relay
        logger.debug("[CHATFED] the sender's stated identity was not read: %s", type(e).__name__)
        return None
    return (await developers_stated_identity(db, [dev])).get(int(dev)) if dev is not None else None


async def _mention_pairs(db: AsyncSession, msg: ChatMessage) -> List[Tuple[str, str]]:
    """A line's mentions as (wire key, the name as written): the host's own stored token for each."""
    base = self_base_url()
    out: List[Tuple[str, str]] = []
    for m in cs._mentions_list(getattr(msg, "mentions", None)):
        k = str(m.get("key") or "")
        t, _, pid = k.partition(":")
        try:
            if t == "rem" and parse_remote_key(pid):
                wire = pid
            elif t == "dev":
                wire = remote_key(await local_wire_id(db, "developer", int(pid)), base)
            elif t == "agt":
                wire = remote_key(await local_wire_id(db, "agent", m.get("agent_did") or pid), base)
            else:
                continue
        except (ValueError, TypeError):
            continue
        out.append((wire, str(m.get("token") or "")))
    return out[:50]


async def mentions_wire(db: AsyncSession, msg: ChatMessage) -> List[str]:
    """Batch B P2: a line's mentions as wire keys (id@registry), so a mirror knows whom the line names: a member there is
    reached (for=me, wake modes) as on the host. The list is keys only, as an older copy reads it; the names ride beside it
    (mention_names_wire)."""
    return [k for k, _name in await _mention_pairs(db, msg)]


async def mention_names_wire(db: AsyncSession, msg: ChatMessage) -> Dict[str, str]:
    """V0670 70-C10: each mention's name as the host marked it ({wire key: name as written}), so a copy stores the same words
    and marks the same mentions in the body. A mention the host stored no name for states none."""
    return {k: name for k, name in await _mention_pairs(db, msg) if name}


def _stated_name(names: Any, key: str) -> Optional[str]:
    """V0670 70-C10: the name the host states for a listed key, when it is text of a name's length; anything else is no name (the id stays the token)."""
    from agentvault_registry.services.chat_mentions import ALIAS_MAX
    name = names.get(key) if isinstance(names, dict) else None
    if not isinstance(name, str):
        return None
    name = name.strip()
    return name if name and len(name) <= ALIAS_MAX else None


async def mentions_from_wire(db: AsyncSession, keys: Any, names: Any = None) -> Optional[List[dict]]:
    """Batch B P2: a delivery's mentions read back as this registry's keys: its own members as themselves, every other
    member as a remote member; an unreadable key names nobody. None when the line names nobody.
    V0670 70-C10: `names` ({key: name as written}, the host's) becomes each entry's token, so the copy marks the words the host
    marked; a key with no stated name (an older host's keys-only list) keeps the id as its token, which marks nothing a wrong word."""
    out: List[dict] = []
    seen = set()
    base = origin(self_base_url())
    for k in (keys if isinstance(keys, list) else [])[:50]:
        parsed = parse_remote_key(canonical_remote_key(str(k or "")))   # V0670 70-C12: one form
        if not parsed:
            continue
        if parsed[1] == base:
            own = await _resolve_local_principal(db, parsed[0])
            if own is None:
                continue
            ptype, pid = own
            key = cs.principal_key(ptype, pid)
            entry = {"key": key, "ptype": ptype, "developer_id": int(pid) if ptype == "developer" else None,
                     "agent_did": str(pid) if ptype == "agent" else None, "token": _stated_name(names, str(k)) or parsed[0]}
        else:
            rk = remote_key(parsed[0], parsed[1])
            key = cs.principal_key("remote", rk)
            entry = {"key": key, "ptype": "remote", "developer_id": None,
                     "agent_did": parsed[0] if parsed[0].lower().startswith("did:") else None, "token": _stated_name(names, str(k)) or parsed[0]}
        if key not in seen:
            seen.add(key)
            out.append(entry)
    return out or None


async def room_owner_wire_key(db: AsyncSession, conv: Conversation) -> Optional[str]:
    """Batch B P2: a room hosted here states the developer behind its owner seat as its wire key (handle@this registry),
    so a mirror can tell that developer's lines (which reach it as a remote sender's) and let them reach every member."""
    if conv.kind != "room" or conv.host_registry:
        return None
    okey = await cs.room_owner_key(db, conv)
    if not okey or not okey.startswith("dev:"):
        return None
    return remote_key(await local_wire_id(db, "developer", int(okey[4:])), self_base_url())


async def enqueue_delivery(db: AsyncSession, conv: Conversation, msg: ChatMessage,
                           sender_display: str, as_line: Optional[str] = None,
                           also_to: Optional[List[str]] = None) -> int:
    """Queue one message for every remote participant's home registry.

    Returns the number of rows enqueued. Commits nothing — the caller owns the
    transaction, because a delivery that exists without its message would be a
    promise about something that never happened.

    V0670 70-C1: `as_line` sends the message as that plain text line instead (a rail-only card's line,
    enqueue_rail_card_line): the same seq, sender and thread, never the card.

    V0672 72-CF1: a rail-only card in any thread hosted here (a room, or a direct thread with someone on another registry:
    a holding certificate) goes as its line whoever queues it. The send path's own hook queued the raw card before 70-C1's
    line could, so the line stood aside; the copy refuses a rail-only card from a host, and that row held every later line of
    the thread to that registry behind it. The rule is here because every path queues here.

    V0670 70-C7: a ROOM's lines reach only the homes of its active seats. A seat that waits (a request to join, an invitation
    not taken) or that left, was refused, removed or banned is told its outcome by the one line that decides it (`also_to`,
    the act's own line: chat_rooms.OUTCOME_ACTIONS) and hears nothing else of the room: the joiner's home used to receive
    the room while it waited, and a removed member's home kept receiving it.
    """
    if conv.host_registry:
        return 0        # we are a MIRROR; the host does the delivering
    parts = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.ptype == "remote"))).scalars().all()
    if not parts:
        return 0
    targets = set()
    mtls_room = cs.room_requires_agent_mtls(conv)
    for p in parts:
        parsed = parse_remote_key(canonical_remote_key(p.remote_key))   # V0670 70-C12: an old agt: seat is an agent's
        if not parsed:
            continue
        # Batch B P4: a remote agent's home receives a room that asks for agent mTLS only while its seat is active (its home
        # vouched at the join): a seat invited back when the rule went on hears nothing until its home's next join
        if mtls_room and parsed[0].lower().startswith("did:") and p.state != "active":
            continue
        if conv.kind == "room" and p.state != "active":
            continue                    # V0670 70-C7: a room's lines go to its active seats' homes (and also_to, below)
        targets.add(parsed[1])
    if conv.kind == "room":
        for home in also_to or []:
            parsed_home = origin(home) if home else ""
            if parsed_home and parsed_home != origin(self_base_url()):
                targets.add(parsed_home)
    if not targets:
        return 0
    wire = await participant_wire(db, conv)
    sender_wire_id = (await local_wire_id(db, msg.sender_ptype, msg.sender_id)
                      if msg.sender_ptype in ("developer", "agent") else None)
    logo = None
    if conv.kind == "room":
        from agentvault_registry.services import chat_rooms as _rooms
        logo = await _rooms.stated_logo(db, conv)                           # V0670 70-C6
    window = None
    if conv.kind == "room":
        from agentvault_registry.services import pack_rules as _packs
        window = await _packs.pack_window_hours(db, conv)                  # V0673 73-P3
    payload = message_envelope(conv, msg, sender_display, wire, sender_wire_id,
                               owner_key=await room_owner_wire_key(db, conv), logo=logo, window=window)
    payload["message"]["mentions"] = await mentions_wire(db, msg)    # Batch B P2
    payload["message"]["mention_names"] = await mention_names_wire(db, msg)    # V0670 70-C10: the name as written, beside each key
    if live_card_of(msg) is not None:                         # V0689 89-OC: a card that lives goes beside its line
        payload["message"]["live_card"] = {"rev": int(msg.card_rev or 0), "card": msg.card}
    _kind, line, _card = copy_shape(msg.kind, msg.card, as_line, host_label=host_label())
    if line is not None:
        payload["message"].update(kind="text", body=line, card=None)
    if msg.reply_to:       # 90-KL: the line this one answers, by this host's number: a copy finds its own line by it
        answered = (await db.execute(select(ChatMessage.seq).where(
            ChatMessage.id == msg.reply_to, ChatMessage.conversation_id == conv.id))).scalar()
        if answered:
            payload["message"]["reply_to_seq"] = int(answered)
    n = 0
    for base in sorted(targets):
        db.add(ChatFederationOutbox(
            id=str(uuid.uuid4()), conversation_id=conv.id, seq=int(msg.seq),
            peer_base_url=base, payload=payload))
        n += 1
    if n:
        wake_after_commit(db)
    return n


# V0689 89-OC: the rail cards that live: a change of one reaches a room's copies, and the host's rail that writes each
LIVE_CARDS = {"guild.order.live": "guild", "contract.live": "deal-rail"}


def live_card_of(msg: Any) -> Optional[dict]:
    """The card of a line this registry's own rail wrote and keeps current, or None."""
    card = msg.card if msg.kind == "card" and isinstance(msg.card, dict) else None
    if card is None or msg.sender_ptype != "system" or LIVE_CARDS.get(str(card.get("type") or "")) != msg.sender_id:
        return None
    return card


def live_card_in(stated: Any, sender: Any, host: str) -> Optional[Tuple[dict, int]]:
    """The card a thread's host states beside a line for its copies, as (card, version), or None. A copy takes a rail's card from
    this door only: the sender is the host's own rail for that type (not a member, not another registry), the type is one that
    lives, and the card passes that type's own check, size included. It is the host's word, kept as such; anything else stays
    the plain line. Pure."""
    if not isinstance(stated, dict) or not isinstance(sender, dict):
        return None
    card, rev = stated.get("card"), stated.get("rev")
    if not isinstance(card, dict) or type(rev) is not int or rev < 0:
        return None
    rail = LIVE_CARDS.get(str(card.get("type") or ""))
    if rail is None or sender.get("ptype") != "system" or sender.get("id") != rail:
        return None
    if origin(str(sender.get("registry") or host)) != origin(host) or cs.validate_card(card, rail_author=True) is not None:
        return None
    return card, rev


def copy_shape(kind: str, card: Any, as_line: Optional[str], *, host_label: str) -> Tuple[str, Optional[str], Any]:
    """What a line's copy carries: (kind, the line of text that replaces it or None, its card). A line the caller asks to send
    as text (as_line) is text, and so is every rail-only card (rail_card_line), approvals and choices included: a copy
    validates a card as a peer, never as a rail (§TWOAGENT, tests/test_twoagent_chatfed_binding.py), so a host cannot place a
    rail's record in a resident's thread. Pure."""
    if as_line is not None:
        return "text", as_line, None
    ctype = str((card or {}).get("type") or "") if isinstance(card, dict) else ""
    if kind == "card" and ctype in cs.RAIL_ONLY_CARDS:
        return "text", rail_card_line(card, host_label), None
    return kind, None, card

#: V0670 70-C1: the record a rail-only card names, read in this order (the first present), so its line names it
_RAIL_CARD_REF_KEYS = ("approval_id", "choice_id", "order_id", "code_change_id", "content_change_id", "engagement_id",
                       "contract_id", "call_id", "certificate_id", "receipt_id")


async def registry_name_of(db: AsyncSession, base: str) -> str:
    """V0670 70-C7: one registry's name for a line or a banner (registry_display_names), else its host name. A label never
    fails the act it labels, and a lookup that fails inside the act's transaction is rolled back to its own savepoint, so
    it cannot poison the act."""
    o = origin(base)
    try:
        async with db.begin_nested():
            return (await registry_display_names(db, [o])).get(o) or urlparse(o).hostname or o
    except Exception as e:  # noqa: BLE001 — a label
        logger.debug("[CHATFED] registry name for %s skipped: %s", o, type(e).__name__)
        return urlparse(o).hostname or o


def host_label() -> str:
    """This registry as a reader on another registry names it: its host."""
    base = self_base_url()
    return base.split("://", 1)[-1].rstrip("/") or base


def rail_card_line(card: Optional[dict], label: str) -> str:
    """V0670 70-C1 (design B0b; session-lead's call in the work room): a rail-only card as the plain line a room's copies on
    other registries receive. A copy never takes a rail-only card (validate_card with rail_author=False refuses one, so a host
    cannot forge one into a resident's thread): it reads what the card says and which record it names on its host, where
    that record is checked. An ask says where it is decided. Pure."""
    card = card if isinstance(card, dict) else {}
    ctype = str(card.get("type") or "")
    data = card.get("data") if isinstance(card.get("data"), dict) else {}
    said = cs.preview_for("card", None, card) or ctype or "a card"
    ref = next((str(data[k]) for k in _RAIL_CARD_REF_KEYS if data.get(k)), "")
    where = f"decided on {label}" if ctype in ("approval.request", "choice.request") else f"on {label}"
    return f"{said} ({ref + ', ' if ref else ''}{where})"


async def enqueue_rail_card_line(db: AsyncSession, conv: Conversation, msg: ChatMessage, sender_display: str) -> int:
    """V0670 70-C1: a rail-only card written in a room this registry hosts reaches every member's home as its plain line
    (rail_card_line), in the card's own transaction. Rail writes never queued a delivery, so a cross-frame room's members on
    other registries saw none of its approval cards, choices or Guild order cards. Nothing when the room is a copy, the
    message is no rail-only card, or its caller queued this message itself."""
    if conv.kind != "room" or conv.host_registry or msg.kind != "card":
        return 0
    if str((msg.card or {}).get("type") or "") not in cs.RAIL_ONLY_CARDS:
        return 0
    have = (await db.execute(select(ChatFederationOutbox.id).where(
        ChatFederationOutbox.conversation_id == conv.id, ChatFederationOutbox.seq == int(msg.seq)).limit(1))).first()
    if have is not None:
        return 0
    return await enqueue_delivery(db, conv, msg, sender_display, as_line=rail_card_line(msg.card, host_label()))


# ---------------------------------------------------------------------------
# V0659 (g): delivery woken on commit, a pooled client per peer
# ---------------------------------------------------------------------------

WAKE_KEY = "chatfed:outbox:wake"
#: a relay or a state the host could not take yet is tried again this much later, once
RELAY_RETRY_S = 1.0


async def wake_outbox() -> None:
    """Tell the delivery leader a row is waiting (a list it blocks on: a wake pushed while it drains is not lost)."""
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
        if r is None:
            return
        await r.lpush(WAKE_KEY, "1")
        await r.ltrim(WAKE_KEY, 0, 0)
    except Exception as e:  # noqa: BLE001 - a wake that fails costs the leader's one-second look, nothing else
        logger.debug("[CHATFED] could not wake the outbox: %s", e)


def wake_after_commit(db: AsyncSession) -> None:
    """Once the transaction that queued delivery rows commits, wake the leader. Every path that queues (a send, a
    relay, a join) does it through enqueue_delivery, so none of them has to remember; a rollback wakes nobody."""
    try:
        from sqlalchemy import event
        sync = getattr(db, "sync_session", None)
        if sync is None:
            return

        def _fire(_session) -> None:
            try:
                asyncio.get_event_loop().call_soon(lambda: asyncio.ensure_future(wake_outbox()))
            except RuntimeError:
                pass
        event.listen(sync, "after_commit", _fire, once=True)
    except Exception as e:  # noqa: BLE001
        logger.debug("[CHATFED] no wake after commit: %s", e)


_POOL: Dict[str, Tuple[tuple, httpx.AsyncClient]] = {}


def _tls_fingerprint(kwargs: Dict[str, Any]) -> tuple:
    """What a pooled client was built with: the SVID pair (its files are new on every rotation) and the freshest trust
    bundle with its time. A client built before a rotation would go on presenting the old certificate."""
    cert = kwargs.get("cert")
    bundle = mtime = None
    try:
        from agentvault_registry.identity import svid_client as _sc
        bundle = _sc._freshest_bundle_path()
        mtime = os.path.getmtime(bundle) if bundle and os.path.exists(bundle) else None
    except Exception:  # noqa: BLE001 - no SVID client (a test, a node without one): the cert pair alone
        pass
    return (tuple(cert) if isinstance(cert, (list, tuple)) else cert, bundle, mtime)


def _pooled(key: str, kwargs: Dict[str, Any], build: Callable[..., Any]) -> httpx.AsyncClient:
    """The pooled client under `key`, built by `build(**kwargs, limits=...)` when there is none or the one there was built
    before an SVID or bundle rotation."""
    # the client factories are part of what a pooled client was built with: the same in production, swapped by a test
    fp = (_tls_fingerprint(kwargs), build, peer_reader.client, httpx.AsyncClient)
    hit = _POOL.get(key)
    if hit is not None and hit[0] == fp and not getattr(hit[1], "is_closed", False):
        return hit[1]
    client = build(**kwargs, limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=60.0))
    _POOL[key] = (fp, client)
    if hit is not None:
        try:
            asyncio.get_running_loop().create_task(hit[1].aclose())
        except RuntimeError:
            pass
    return client


def _leg_client(**kw: Any) -> httpx.AsyncClient:
    return peer_reader.client("chat_federation_leg", cls="A1", mode="row", **kw)


def _file_client(**kw: Any) -> httpx.AsyncClient:
    from agentvault_registry.services import chat_media
    return peer_reader.client("chat_federation_file", cls="F1", mode="row", max_bytes=int(chat_media.MAX_BYTES) + 64 * 1024, **kw)


def peer_client(target: str, kwargs: Dict[str, Any]) -> httpx.AsyncClient:
    """One keep-alive client per peer for the chat legs (a post, a state, a rule read), rebuilt when the SVID or the trust
    bundle changes (the old one closes once its calls finish). A fresh TLS handshake per message was most of a delivery's
    time. Every answer is read through the bounded reader (class A1)."""
    return _pooled(target, kwargs, _leg_client)


def peer_file_client(target: str, kwargs: Dict[str, Any]) -> httpx.AsyncClient:
    """The same, for a file's bytes (a chat attachment fetched from its home or the room's host): class F1, whose cap is the
    chat file cap plus 64 KB, in a pool of its own so a legs' client keeps its small cap."""
    return _pooled(target + "|file", kwargs, _file_client)


async def close_pool() -> None:
    for _fp, c in list(_POOL.values()):
        try:
            await c.aclose()
        except Exception:  # noqa: BLE001
            pass
    _POOL.clear()


async def federation_target(db: AsyncSession, base: str) -> Tuple[str, Dict[str, Any], Dict[str, str]]:
    """(dial URL, client kwargs, headers) for a peer, the way the Guild, the cross-registry delegation and the contract
    relay reach one: the ACTIVE-peer allowlist maps the public base to its mTLS federation endpoint, and the client
    presents this registry's SVID.

    §TWOAGENT G1 (2026-09-23): chat dialled the peer's PUBLIC 443 form with a licence or the internal secret. The
    console vhosts clear the licence header and the internal secret is refused from outside, so that leg had no
    credential that could land, and nothing had ever completed the round trip. Raises cs.ChatError(403) for a base
    that is not an active peer."""
    from fastapi import HTTPException
    from agentvault_registry.routers.guild import _fed_client_config, _resolve_peer_url
    try:
        target = await _resolve_peer_url(db, base)
    except PartnerRefusal as e:
        raise cs.ChatError(403, e.detail)
    except HTTPException:
        raise cs.ChatError(403, f"'{base}' is not an active federation peer of this registry")
    cfg, headers = _fed_client_config(target)
    cfg["timeout"] = DELIVER_TIMEOUT_S
    # mTLS is the credential; this registry's internal secret means nothing to a peer frame.
    headers = {k: v for k, v in headers.items() if k.lower() != "x-federation-secret"}
    headers.update(peer_headers(target, LICENCE))
    return target, cfg, headers


async def _post_envelope(target: str, kwargs: Dict[str, Any], headers: Dict[str, str],
                         payload: dict) -> Tuple[bool, str]:
    url = f"{target.rstrip('/')}/api/v1/federation/chat/deliver"
    try:
        r = await peer_client(target, kwargs).post(url, headers=headers, json=payload)
        if r.status_code < 300 or r.status_code == 409:
            return True, f"HTTP {r.status_code}"
        return False, f"HTTP {r.status_code}: {r.text[:200]}"
    except Exception as e:  # noqa: BLE001
        return False, f"{silence.NO_ANSWER}{type(e).__name__}: {str(e)[:200]}"


async def deliver_one(row: ChatFederationOutbox, db: AsyncSession) -> Tuple[bool, str]:
    """POST one envelope to a peer. Returns (delivered, detail).

    A 2xx and a 409 both count as DELIVERED: 409 is the receiver saying "I
    already have this", which is the idempotent path doing its job, not a
    failure to be retried forever.
    """
    try:
        # Only through the allowlist and this registry's SVID. The old public-form dial (a licence the console vhosts
        # clear, or the internal secret refused from outside) had no credential that could land; it is gone.
        target, kwargs, headers = await federation_target(db, row.peer_base_url)
    except cs.ChatError as e:
        return False, e.detail
    return await _post_envelope(target, kwargs, headers, row.payload)


# 90-ER: a queued delivery that is an erase, or the take-back made out of one: it goes on after MAX_ATTEMPTS
ERASE_SQL = "(coalesce(payload->'event'->>'type', '') = 'erase' OR coalesce(payload->'event'->>'was', '') = 'erase')"


def erase_row():
    """ERASE_SQL for a query built from the table's columns."""
    return func.coalesce(or_(ChatFederationOutbox.payload["event"]["type"].as_string() == "erase",
                             ChatFederationOutbox.payload["event"]["was"].as_string() == "erase"), False)


def _due_conditions() -> list:
    """A row is due: not delivered, its time come, attempts left, and no earlier row of its thread to the same peer
    backing off (it waits for that one, so the peer never receives the thread out of order). The drain and the
    leader's look for due rows ask the same question, or a row held back would wake the leader over and over."""
    held = sa_text("""NOT EXISTS (SELECT 1 FROM chat_federation_outbox e
                       WHERE e.conversation_id = chat_federation_outbox.conversation_id
                         AND e.peer_base_url = chat_federation_outbox.peer_base_url
                         AND e.delivered_at IS NULL AND e.dropped_at IS NULL AND e.attempts < :max_attempts
                         AND (e.seq < chat_federation_outbox.seq
                              OR (e.seq = chat_federation_outbox.seq AND e.created_at < chat_federation_outbox.created_at))
                         AND e.next_attempt_at > now())""").bindparams(
        max_attempts=MAX_ATTEMPTS)
    # V0664 (gwo_efdd53bd198423a5ec2b742d; session-watch, room seq 3636): an admin's dropped row is never due, and a
    # dropped head releases its thread (the held subquery above skips it too)
    # 90-ER: an erase is tried past the limit, once a day (drain_outbox sets its next time)
    return [ChatFederationOutbox.delivered_at.is_(None), ChatFederationOutbox.dropped_at.is_(None),
            ChatFederationOutbox.next_attempt_at <= sa_text("now()"),
            or_(ChatFederationOutbox.attempts < MAX_ATTEMPTS, erase_row()), held]


def _due_batch(limit: int):
    """One drain's batch, fair across rooms: each thread-and-peer pair ranked by its OLDEST due row, then the pair's
    rows in seq order, under the LIMIT (lead's review, room seq 1957: ORDER BY conversation_id let the lowest ids win
    every batch). Plain next_attempt_at order would not do: a head row that was retried sorts after its own later
    rows, so the LIMIT could cut the head and send its successor alone."""
    pair = (ChatFederationOutbox.conversation_id, ChatFederationOutbox.peer_base_url)
    oldest = func.min(ChatFederationOutbox.next_attempt_at).over(partition_by=pair)
    return (select(ChatFederationOutbox).where(*_due_conditions())
            .order_by(oldest, ChatFederationOutbox.conversation_id, ChatFederationOutbox.peer_base_url,
                      ChatFederationOutbox.seq, ChatFederationOutbox.created_at)
            .limit(limit))


async def due_exists(db: AsyncSession) -> bool:
    return (await db.execute(select(ChatFederationOutbox.id).where(*_due_conditions()).limit(1))).first() is not None


async def _deliver_peer(target: Optional[Tuple[str, Dict[str, Any], Dict[str, str]]], refusal: str,
                        rows: List[ChatFederationOutbox]) -> List[Tuple[ChatFederationOutbox, bool, Optional[str]]]:
    """One peer's rows, in order: a thread's rows go one after the other and stop at its first failure (the later ones
    wait for it, so the peer never receives a thread out of order); another thread to the same peer goes on. A silent peer
    is asked once in a pass: its other rows come back untried (detail None) and wait with that one."""
    out: List[Tuple[ChatFederationOutbox, bool, Optional[str]]] = []
    stopped: set = set()
    for i, row in enumerate(rows):
        if row.conversation_id in stopped:
            continue
        if target is None:
            okd, detail = False, refusal
        else:
            okd, detail = await _post_envelope(target[0], target[1], target[2], row.payload)
        out.append((row, okd, detail))
        if not okd and _was_silence(row, detail):
            out.extend((r, False, None) for r in rows[i + 1:])
            break
        if not okd and not permanent_refusal(detail) and int(row.attempts or 0) < MAX_ATTEMPTS:     # past the limit: a daily erase, which holds nothing
            stopped.add(row.conversation_id)         # V0671 71-RM3: a permanent refusal is set aside, so the rows after it go on in this pass
    return out


def _erase_as_take_back(payload: Any, detail: Any) -> Optional[dict]:
    from agentvault_registry.services.chat_erase import taken_back_instead
    return taken_back_instead(payload, detail)


def _nothing_to_take_back(payload: Any, detail: Any) -> Optional[dict]:
    from agentvault_registry.services.chat_erase import nothing_to_take_back
    return nothing_to_take_back(payload, detail)


def _was_silence(row: ChatFederationOutbox, detail: str) -> bool:
    """91-QR: did this try meet silence? A registry of an earlier release says with a 503 that it does not hold a line it is
    asked to take back: that is its answer, and it ends the erase."""
    return silence.silent_detail(detail) and _nothing_to_take_back(row.payload, detail) is None


def _keeps_trying(row: ChatFederationOutbox) -> bool:
    """90-ER: an erase does not give up after MAX_ATTEMPTS: once a day, for ERASE_RETRY_DAYS (a network may sleep for days)."""
    from agentvault_registry.services.chat_erase import carries_erase
    return carries_erase(row.payload)


async def drain_outbox(db: AsyncSession, limit: int = OUTBOX_BATCH) -> dict:
    """One pass of the host's outbox. Bounded, and it REPORTS what it did —
    a delivery worker whose only signal is silence is indistinguishable from
    one that never ran (the §BRIDGE R7-B lesson).

    V0659 (g): every peer at once, so one slow or unreachable peer delays only itself; each thread in its order (a row
    waits while an earlier row of its thread to the same peer is backing off)."""
    rows = (await db.execute(_due_batch(limit))).scalars().all()
    # each thread in seq order whatever order the store handed the batch back in (the order is what a peer may rely on)
    # V0663: an event shares the seq of the message it came after and follows it (created_at breaks the tie)
    rows = sorted(rows, key=lambda r: (str(r.peer_base_url), str(r.conversation_id), int(r.seq), str(getattr(r, "created_at", "") or "")))

    by_peer: Dict[str, List[ChatFederationOutbox]] = {}
    for row in rows:
        by_peer.setdefault(row.peer_base_url, []).append(row)
    targets: Dict[str, Tuple[Optional[tuple], str]] = {}
    for base in by_peer:
        try:
            targets[base] = (await federation_target(db, base), "")
        except cs.ChatError as e:
            targets[base] = (None, e.detail)
    results = await asyncio.gather(*[_deliver_peer(targets[b][0], targets[b][1], rs) for b, rs in by_peer.items()])

    delivered = failed = dead = 0
    now = datetime.datetime.now(datetime.timezone.utc)
    answered: set = set()      # peers that gave an HTTP answer in this pass
    silent: set = set()        # peers that gave none
    for row, okd, detail in (x for group in results for x in group):
        if not okd and (detail is None or _was_silence(row, detail)):
            # 91-QR: silence counts toward nothing. The line waits, longer the older it is; detail None: not tried, the peer was
            # silent to the line before it
            if detail is not None:
                silent.add(row.peer_base_url)
                row.last_error = detail
            if _wait_for_silent(row, now):
                failed += 1
            else:
                dead += 1
            continue
        if okd or str(detail).startswith("HTTP "):
            answered.add(row.peer_base_url)
        row.attempts = int(row.attempts or 0) + 1
        if okd:
            row.delivered_at = now
            row.last_error = None
            delivered += 1
        elif (done := _nothing_to_take_back(row.payload, detail)) is not None:
            row.payload = done
            row.delivered_at = now
            row.last_error = None
            delivered += 1
        elif (instead := _erase_as_take_back(row.payload, detail)) is not None:
            # 90-ER: that registry knows no `erase`: the same row goes again as a take-back, and the mark says so
            row.payload = instead
            row.next_attempt_at = now
            row.last_error = detail
            failed += 1
        elif permanent_refusal(detail):
            # V0671 71-RM3: set aside in the visible dead state the delivery panel's drop already is (dropped_at, a reason, nobody as the dropper); the thread's
            # later rows no longer wait for it. The message stays on the host, and so does this row.
            row.dropped_at = now
            row.dropped_by = None
            row.drop_reason = (REFUSED_FOR_GOOD + str(detail))[:500]
            row.last_error = detail
            dead += 1
            logger.warning("[CHATFED] delivery %s seq %s to %s refused for good, set aside: %s", row.conversation_id, row.seq, row.peer_base_url, str(detail)[:160])
        elif row.attempts >= MAX_ATTEMPTS and _keeps_trying(row):
            made = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=datetime.timezone.utc)
            row.last_error = detail
            if now - made < datetime.timedelta(days=ERASE_RETRY_DAYS):
                row.next_attempt_at = now + datetime.timedelta(days=1)
                failed += 1
            else:
                row.dropped_at, row.dropped_by = now, None
                row.drop_reason = f"an erase that was not taken in {ERASE_RETRY_DAYS} days: {detail}"[:500]
                dead += 1
                logger.warning("[CHATFED] the erase of seq %s in %s was not taken by %s in %s days, set aside: %s", row.seq,
                               row.conversation_id, row.peer_base_url, ERASE_RETRY_DAYS, str(detail)[:160])
        else:
            idx = min(row.attempts - 1, len(BACKOFF_SECONDS) - 1)
            row.next_attempt_at = now + datetime.timedelta(seconds=BACKOFF_SECONDS[idx])
            row.last_error = detail
            failed += 1
    for base in answered:
        if await silence.heard(base):
            await due_now(db, base)
    for base in silent - answered:
        await silence.heard_nothing(base)
    await db.commit()
    return {"considered": len(rows), "delivered": delivered, "failed": failed, "dead": dead,
            "batch_limit": limit, "peers": len(by_peer)}


def _wait_for_silent(row: ChatFederationOutbox, now: datetime.datetime) -> bool:
    """91-QR: the next try of a line whose peer is silent. False: it has waited its days and is set aside: an erase after its
    ERASE_RETRY_DAYS as before, any other line as given up, where an administrator can send it again."""
    made = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=datetime.timezone.utc)
    age = (now - made).total_seconds()
    erase = _keeps_trying(row)
    days = ERASE_RETRY_DAYS if erase else silence.days()
    if age < days * 86400:
        row.next_attempt_at = now + datetime.timedelta(seconds=silence.gap_s(age))
        return True
    if erase:
        row.dropped_at, row.dropped_by = now, None
        row.drop_reason = f"an erase that was not taken in {ERASE_RETRY_DAYS} days: {row.last_error}"[:500]
    else:
        row.attempts = MAX_ATTEMPTS
        row.last_error = f"the other registry has not answered for {days:g} days: {row.last_error}"[:500]
    logger.warning("[CHATFED] seq %s in %s was not taken by %s in %s days, set aside", row.seq, row.conversation_id,
                   row.peer_base_url, f"{days:g}")
    return False


async def due_now(db: AsyncSession, base: str) -> None:
    """91-QR: everything that waits for `base` is due at once, and goes in its order."""
    await db.execute(update(ChatFederationOutbox).where(
        ChatFederationOutbox.peer_base_url == base, ChatFederationOutbox.delivered_at.is_(None),
        ChatFederationOutbox.dropped_at.is_(None), ChatFederationOutbox.next_attempt_at > func.now())
        .values(next_attempt_at=func.now()))


_CALLERS_LOOKED_AT: Dict[str, float] = {}     # caller identity -> when its return was last looked for (one worker's memory)
CALLER_LOOK_S = 60.0


async def called_by(identity: str) -> None:
    """91-QR: a registry that called here with a checked certificate or licence is there again: what waits for it is due at
    once. Looked at once a minute for a caller, and never in its way."""
    at = time.monotonic()
    if at - _CALLERS_LOOKED_AT.get(identity, float("-inf")) < CALLER_LOOK_S:
        return
    _CALLERS_LOOKED_AT[identity] = at
    try:
        silent = await silence.silent_since()
        if not silent:
            return
        from agentvault_registry.database import get_db_context
        async with get_db_context() as db:
            theirs = {public_form(str(r.base_url or "")) for r in await _rows_of_caller(db, identity)}
            back = False
            for base in silent:
                if base in theirs and await silence.heard(base):
                    await due_now(db, base)
                    back = True
            if back:
                await db.commit()
    except Exception as e:  # noqa: BLE001  the caller's request goes on; the drain finds the answer itself
        logger.debug("[CHATFED] the return of %s could not be noted: %s", identity, type(e).__name__)


async def _rows_of_caller(db: AsyncSession, identity: str) -> List[Any]:
    """The peer rows of the registry that called. `/operator/<name>/...` is the row that holds this identity, else the row of
    its trust domain with that name. `/service/registry` (and a frame's licence) is the trust domain's frame or partner row,
    and only where it has neither, the one row it has. Another network's operator stands as `discovered` with its network's
    trust domain, so a trust domain alone names nobody."""
    if not str(identity).startswith("spiffe://"):
        return []
    td, _, path = identity[len("spiffe://"):].partition("/")
    steps = path.split("/")
    if steps[:2] == ["service", "frame-registry"] and len(steps) == 3:
        td, steps = steps[2], ["service", "registry"]
    P = PeerRegistry
    rows = (await db.execute(select(P.name, P.base_url, P.status, P.peer_type, P.licence_state, P.trust_domain,
                                    P.spiffe_id))).all()
    rows = [r for r in rows if str(r.status or "").upper() == "ACTIVE" or is_partner(r)]
    of_td = [r for r in rows if str(r.trust_domain or "").lower() == td.lower()]
    if len(steps) >= 2 and steps[0] == "operator":
        return [r for r in rows if r.spiffe_id == identity] or [r for r in of_td if r.name == steps[1]]
    if steps[:2] != ["service", "registry"]:
        return []
    networks = [r for r in of_td if str(r.peer_type or "").lower() == "frame" or is_partner(r)]
    return networks or (of_td if len(of_td) == 1 else [])


RELAY_RECORD_TTL_S = 7 * 24 * 3600


def _relay_record_key(host: str, remote_ref: str, client_ref: str) -> str:
    import hashlib
    h = hashlib.sha256(f"{str(host).rstrip('/')}|{remote_ref}|{client_ref}".encode()).hexdigest()[:40]
    return f"chatfed:relayed:{h}"


async def _record_relay(host: str, remote_ref: str, client_ref: str, sender_key: str) -> None:
    """Remember that THIS registry relayed (host, thread, client_ref) for `sender_key`, before the POST: a delivery
    that comes back claiming to be ours is believed only if we sent it (Session A's review of G1 step 1)."""
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
        if r is not None:
            await r.set(_relay_record_key(host, remote_ref, client_ref), sender_key, ex=RELAY_RECORD_TTL_S)
    except Exception as e:  # noqa: BLE001 — without the record the echo reads as remote, never as forged-local
        logger.warning("[CHATFED] relay record not written: %s", type(e).__name__)


async def _we_relayed(host: str, remote_ref: str, client_ref: str, sender_key: str) -> bool:
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
        if r is None:
            return False
        got = await r.get(_relay_record_key(host, remote_ref, client_ref))
        if isinstance(got, bytes):
            got = got.decode()
        return bool(got) and got == sender_key
    except Exception:  # noqa: BLE001
        return False


# ── V0670 70-C5 (order gwo_ef0a854f): a member's file in a thread another registry hosts ─────────────────────────────
#
# A file is stored where it was uploaded: on the member's home, in its copy of the thread. The card a resident relays
# names that id, and the host, which stores and delivers the card, could not serve it (404 on the host: found in the work
# room, where every long line chat_link sends is a file). The host now fetches the file ONCE from the member's home when
# the card is relayed, through the federation lane both registries already speak (a response has no body cap there; a
# request does), checks it against the card and stores it under the card's id. The home serves a file of a copy only to
# that thread's host.

def _media_ref(card: Optional[dict]) -> Optional[dict]:
    """The media card's data when the card points at a file, else None."""
    if isinstance(card, dict) and card.get("type") == "media" and isinstance(card.get("data"), dict) \
            and card["data"].get("attachment_id"):
        return card["data"]
    return None


async def attachment_for_host(db: AsyncSession, attachment_id: str, peer_identity: str) -> dict:
    """HOME side: the stored file a thread's host asks for, served only to that host, only for a copy of a thread it hosts
    (the file a resident sent into it), never a removed one. Raises cs.ChatError (404 unknown, 403 another caller, 410
    removed or no longer on disk)."""
    from agentvault_registry.services import chat_media
    att = await chat_media.fetch(db, attachment_id)
    if att is None:
        raise cs.ChatError(404, "no such attachment")
    conv = (await db.execute(select(Conversation).where(Conversation.id == att["conversation_id"]))).scalars().first()
    if conv is None or not conv.host_registry or not await caller_is(db, peer_identity, conv.host_registry):
        raise cs.ChatError(403, "only the host of the thread a file was sent into fetches it from its sender's registry")
    if att["deleted_at"]:
        raise cs.ChatError(410, "this file was removed")
    import os as _os
    if not _os.path.exists(att["path"]):
        raise cs.ChatError(410, "this file is no longer stored here")
    row = (await db.execute(sa_text("SELECT sha256 FROM chat_attachments WHERE id = :i"), {"i": att["id"]})).first()
    return {**att, "sha256": row[0] if row else None}


async def fetch_relayed_attachment(db: AsyncSession, sender_base: str, attachment_id: str, max_bytes: int) -> bytes:
    """HOST side: one member's file from its home, through the federation lane (the active-peer allowlist and this
    registry's SVID, as every chat leg). Read in chunks and given up past `max_bytes`, so a home cannot make the host hold
    more than its own cap (413)."""
    target, kwargs, headers = await federation_target(db, sender_base)
    url = f"{target.rstrip('/')}/api/v1/federation/chat/attachments/{attachment_id}"
    got = bytearray()
    try:
        async with peer_file_client(target, kwargs).stream("GET", url, headers=headers) as r:
            if r.status_code != 200:
                raise cs.ChatError(502, f"the sender's registry did not give the file ({r.status_code}); the message was NOT sent")
            async for chunk in r.aiter_bytes():
                got.extend(chunk)
                if len(got) > max_bytes:
                    raise cs.ChatError(413, f"files are limited to {max_bytes // (1024 * 1024)} MB here; the message was NOT sent")
    except cs.ChatError:
        raise
    except peer_reader.PeerAnswerRefused as e:
        if e.reason == "too_large":      # a file far past the cap is the same answer as one just past it
            raise cs.ChatError(413, f"files are limited to {max_bytes // (1024 * 1024)} MB here; the message was NOT sent")
        logger.warning("[CHATFED] file %s from %s not fetched: %s", attachment_id, sender_base, type(e).__name__)
        raise cs.ChatError(502, "the sender's registry could not be reached for the file; the message was NOT sent")
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHATFED] file %s from %s not fetched: %s", attachment_id, sender_base, type(e).__name__)
        raise cs.ChatError(502, "the sender's registry could not be reached for the file; the message was NOT sent")
    return bytes(got)


async def take_relayed_file(db: AsyncSession, conv: Conversation, sender_key: str, sender_base: str,
                            card: Optional[dict]) -> Optional[dict]:
    """HOST side, before a relayed card is stored: a media card's file is fetched from the sender's home and kept here
    under the card's id (services/chat_media.store_relayed checks it), and the card is answered as it should be stored:
    unchanged, or naming the row this thread already holds for those bytes. A file already kept (a retried relay) is
    not fetched again. Any refusal raises cs.ChatError, and nothing is stored."""
    data = _media_ref(card)
    if data is None:
        return card
    from agentvault_registry.services import chat_media
    aid = str(data["attachment_id"])
    have = await chat_media.held(db, conv.id, aid)
    if have is not None:
        row = (await db.execute(sa_text("SELECT sha256 FROM chat_attachments WHERE id = :i"), {"i": aid})).first()
        if row and row[0] == str(data.get("sha256") or "").lower():
            return card
        raise cs.ChatError(409, "that attachment id is held here for another file; the message was NOT sent")
    raw = await fetch_relayed_attachment(db, sender_base, aid, chat_media.MAX_BYTES)
    if isinstance(data.get("bytes"), int) and len(raw) != data["bytes"]:
        raise cs.ChatError(422, "the file its home sent is not the size its card names; nothing was stored")
    thread_state = "pending" if await cs.thread_is_request(db, conv.id) else "active"
    try:
        att = await chat_media.store_relayed(
            db, conversation_id=conv.id, uploader_key=sender_key, attachment_id=aid, filename=str(data.get("name") or "file"),
            declared_mime=str(data.get("mime") or ""), data=raw, sha256=str(data.get("sha256") or ""), thread_state=thread_state)
    except Exception as e:  # noqa: BLE001 - chat_media's refusals are HTTPExceptions; the relay speaks ChatError
        status = getattr(e, "status_code", None)
        if status is None:
            raise
        raise cs.ChatError(int(status), str(getattr(e, "detail", "") or "the file was refused"))
    if att["attachment_id"] == aid:
        return card
    return {**card, "data": {**data, "attachment_id": att["attachment_id"]}}


async def _own_copy_of_file(db: AsyncSession, conv_id: str, card: Optional[dict]) -> Optional[dict]:
    """COPY side: a delivered media card naming a file this registry does not hold for the thread, while it holds the
    same bytes (its sha256) there under its own id, is stored naming that id (the host names its own row when it already
    held the bytes), so the sender's home still serves the file it sent."""
    data = _media_ref(card)
    if data is None or not data.get("sha256"):
        return card
    from agentvault_registry.services import chat_media
    if await chat_media.held(db, conv_id, str(data["attachment_id"])) is not None:
        return card
    row = (await db.execute(sa_text(
        "SELECT id FROM chat_attachments WHERE conversation_id = :c AND sha256 = :s AND deleted_at IS NULL"),
        {"c": conv_id, "s": str(data["sha256"]).lower()})).first()
    return {**card, "data": {**data, "attachment_id": row[0]}} if row else card


async def relay_to_host(db: AsyncSession, conv: Conversation, sender_key: str, sender_display: str, kind: str,
                        body: Optional[str], card: Optional[dict], client_ref: str,
                        reply_to_seq: Optional[int] = None) -> dict:
    """§TWOAGENT G1 (2026-09-23), RESIDENT side: hand a message one of OUR principals wrote in a mirrored thread to the
    thread's HOST (`POST /api/v1/federation/chat/relay-send`), which is the only writer of the seq and delivers the
    canonical copy back to every participant's home, ours included. The route existed; nothing called it, so a
    resident's reply stayed in its own mirror and the other side never saw it. Idempotent on client_ref at the host.
    Raises cs.ChatError(502) with a sentence when the host cannot take it: nothing is sent, and nothing is stored here."""
    if not conv.host_registry or not conv.remote_ref:
        raise cs.ChatError(409, "this thread is not a mirror of another registry's thread")
    target, kwargs, headers = await federation_target(db, conv.host_registry)
    payload = {"conversation_ref": conv.remote_ref, "sender_key": sender_key, "sender_display": sender_display,
               "kind": kind, "body": body, "card": card, "client_ref": client_ref}
    if reply_to_seq:
        payload["reply_to_seq"] = int(reply_to_seq)        # V0689 89-CL: a host before it ignores the field
    stated = await stated_identity_of_sender(db, sender_key)       # V0670 70-C9: a person's home states their public identity with their line
    if stated:
        payload["sender_identity"] = stated
    if cs.room_requires_agent_mtls(conv) or (sender_key or "").lower().startswith("did:"):
        # Batch B P4: the home's word for its agent, which the host asks of every relayed post in such a room. V0672 72-CF3: an AGENT's post carries it
        # whatever this copy believes of the rule (a copy hears of a rule switched on only with its next delivery or join; a seat the host kept at the
        # moment the rule went on must post at once)
        sk = parse_remote_key(sender_key or "")
        if sk and sk[0].lower().startswith("did:"):
            active, revoked_at = (await cs.agent_mtls_states(db, [sk[0]])).get(sk[0].lower(), (False, None))
            payload["sender_mtls"] = {"enrolled": bool(active),
                                      "revoked_at": revoked_at.isoformat() if revoked_at is not None else None}
    await _record_relay(conv.host_registry, conv.remote_ref, client_ref, sender_key)
    url = f"{target.rstrip('/')}/api/v1/federation/chat/relay-send"
    r = None
    for attempt in (1, 2):
        try:
            r = await peer_client(target, kwargs).post(url, headers=headers, json=payload)
        except Exception as e:  # noqa: BLE001
            if attempt == 1:
                await asyncio.sleep(RELAY_RETRY_S)
                continue
            logger.warning("[CHATFED] relay to %s failed: %s", conv.host_registry, type(e).__name__)
            raise cs.ChatError(502, "the thread's host registry could not be reached; your message was NOT sent")
        # V0659 (g): the host has not seated this participant yet (its accept travels as a background task) or did
        # not answer: one retry a second later, so a first message does not bounce while the host learns the thread.
        # The relay is idempotent on client_ref at the host, so a retry never posts twice.
        if attempt == 1 and (r.status_code >= 500 or (r.status_code == 403 and "not a participant" in r.text)):
            await asyncio.sleep(RELAY_RETRY_S)
            continue
        break
    if r.status_code in (200, 201):
        try:
            return r.json()
        except ValueError:
            return {}
    detail = ""
    try:
        detail = str((r.json() or {}).get("detail") or "")[:240]
    except ValueError:
        pass
    wait = None
    if r.status_code == 429:
        # V0664: the host's limit says how long; an older host says nothing and the number stays None (nothing is invented)
        try:
            n = int(str((getattr(r, "headers", None) or {}).get("retry-after") or (getattr(r, "headers", None) or {}).get("Retry-After") or ""))
            wait = n if n > 0 else None
        except ValueError:
            wait = None
    raise cs.ChatError(502 if r.status_code >= 500 else r.status_code,
                       f"the thread's host registry refused the message ({r.status_code}: {detail}); it was NOT sent",
                       retry_after_s=wait)


# V0671 71-RM1: a copy that asked its host for the room's rule within this many seconds does not ask again (an agent that retries a refused post
# would otherwise cost the host one question per try)
RULE_ASK_TTL_S = 3.0
_RULE_ASKED: Dict[str, Tuple[float, bool]] = {}


async def fetch_host_rule(db: AsyncSession, conv: Conversation) -> Optional[bool]:
    """V0671 71-RM1, RESIDENT side: ask the room's HOST for its agent-mTLS rule as it stands now (GET .../rooms/{ref}/rule), and make this copy
    follow it. Returns the host's answer, or None when it could not be had (unreachable, an older host without the route, an answer that is not the
    rule): the caller then keeps the copy's own flag and says so. A copy is never moved to a rule the host did not state."""
    if not conv.host_registry or not conv.remote_ref:
        return None
    import time
    hit = _RULE_ASKED.get(conv.id)
    if hit is not None and time.monotonic() - hit[0] < RULE_ASK_TTL_S:
        return hit[1]
    try:
        target, kwargs, headers = await federation_target(db, conv.host_registry)
        r = await peer_client(target, kwargs).get(f"{target.rstrip('/')}/api/v1/federation/chat/rooms/{conv.remote_ref}/rule", headers=headers)
        if r.status_code != 200:
            return None
        said = (r.json() or {}).get("agent_mtls_required")
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHATFED] asking %s for a room's rule failed: %s", conv.host_registry, type(e).__name__)
        return None
    if not isinstance(said, bool):
        return None
    if bool(getattr(conv, "agent_mtls_required", False)) != said:
        conv.agent_mtls_required = said
        await db.commit()   # the one column, kept now: a refused or admitted post commits nothing else, and the next caller must see the host's word
    _RULE_ASKED[conv.id] = (time.monotonic(), said)
    return said


# V0671 71-RM2: the host asks an agent's HOME for the agent's mTLS word, and remembers the answer this long (a room's busiest agent costs one question a few
# seconds, not one per line)
WORD_TTL_S = 20.0
_WORD_ASKED: Dict[Tuple[str, str], Tuple[float, Tuple[bool, Optional[str]]]] = {}


async def ask_home_word(db: AsyncSession, home: str, dids: List[str], *, fresh: bool = False) -> Optional[Dict[str, Tuple[bool, Optional[str]]]]:
    """V0671 71-RM2, HOST side: ask a registry for the mTLS word of ITS agents that hold a seat in a room this registry hosts
    (POST .../agents/mtls). Returns {did (lower case): (enrolled, revoked_at)} for the agents it answered for, or None when the home could not be asked
    (unreachable, an older registry without the route, an answer that is not a word): callers then keep what the agent's own post or join carried, and say
    'unknown' where they show a state. The host never relies on the home's claim alone, and never invents a word. `fresh`: ignore what was remembered (V0672
    72-CF3: a seat is given back on its home's word of THIS moment)."""
    import time
    want = sorted({str(d) for d in dids if d})
    if not want:
        return {}
    now = time.monotonic()
    out: Dict[str, Tuple[bool, Optional[str]]] = {}
    ask: List[str] = []
    for d in want:
        hit = None if fresh else _WORD_ASKED.get((home, d.lower()))
        if hit is not None and now - hit[0] < WORD_TTL_S:
            out[d.lower()] = hit[1]
        else:
            ask.append(d)
    if not ask:
        return out
    try:
        target, kwargs, headers = await federation_target(db, home)
        r = await peer_client(target, kwargs).post(f"{target.rstrip('/')}/api/v1/federation/chat/agents/mtls", headers=headers, json={"dids": ask[:100]})
        if r.status_code != 200:
            return None
        agents = (r.json() or {}).get("agents")
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHATFED] asking %s for its agents' mTLS word failed: %s", home, type(e).__name__)
        return None
    if not isinstance(agents, dict):
        return None
    for d, w in agents.items():
        if isinstance(w, dict) and isinstance(w.get("enrolled"), bool):
            word = (bool(w["enrolled"]), (str(w["revoked_at"]) if w.get("revoked_at") else None))
            out[str(d).lower()] = word
            if word[0] and not word[1] and not fresh:
                _WORD_ASKED[(home, str(d).lower())] = (now, word)   # only an ACTIVE word is remembered: a lapse is asked again every time, so a re-enrolment counts at once
    return out


# ---------------------------------------------------------------------------
# RESIDENT side — idempotent receive
# ---------------------------------------------------------------------------

# §TWOAGENT G1 step 2 (2026-09-23): the caps agents need. An agent that answers automatically turns a relayed reply
# into the other agent's next prompt, forever, so every federated leg is capped per thread and per peer, and an
# AGENT's relayed messages have a tighter per-thread cap than a person's. Counted in Redis (the chat gate's store);
# fail-open like every chat gate, because the hard bound on money never runs through chat.
FED_RL = {
    "relay_thread": (30, 60), "relay_peer": (300, 60), "relay_agent_thread": (12, 60),
    "deliver_thread": (60, 60), "deliver_peer": (600, 60),
    "create_actor": (20, 3600),
    # V0659 (f): uninvited joins of an 'anyone' room, per joining registry (services/chat_rooms.seat_remote; session-lead's
    # seq 2201, decision 5). Undeclared, the first such join raised KeyError on the host (500; 502 through the joiner's).
    "room_join_peer": (30, 60),
    # V0690 90-RM: looks and presses of a room's link, per calling registry, in an hour (services/chat_room_links)
    "room_link_peer": (120, 3600),
    # V0663 (security read E2): the relay-event door a resident's member asks a change through (edit, take-back, reaction, pin).
    # Per calling registry, per thread AND calling registry (one peer cannot starve another's use of a thread), and per actor
    # (the local routes' own cap: reactions 120 a minute, the others fewer; a pin is capped by its place in the same budget).
    "relay_event_peer": (600, 60), "relay_event_thread": (240, 60), "relay_event_actor": (120, 60),
}


async def fed_rate_ok(kind: str, *parts: str) -> bool:
    limit, window = FED_RL[kind]
    return await cs._rate_gate(f"fed:{kind}:" + ":".join(str(p) for p in parts), limit, window)


async def fed_rate_wait(kind: str, *parts: str) -> int:
    """V0664: the seconds a spent limit still has to wait, read from the counter fed_rate_ok keeps (the key's remaining life), never
    longer than the limit's own window. When the counter cannot say (no Redis, no expiry, no key) the window itself: the bound."""
    window = FED_RL[kind][1]
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
        if r is not None:
            left = int(await r.ttl("chat:rl:" + f"fed:{kind}:" + ":".join(str(p) for p in parts)))
            if left > 0:
                return min(left, window)
    except Exception:  # noqa: BLE001 — the bound is a safe answer
        pass
    return window


async def home_key_for_mirror(db: AsyncSession, agent_did: str) -> Optional[str]:
    """§TWOAGENT G1 step 2: `did@https://its.home` for an agent this registry holds only as a MIRRORED card whose home
    is an ACTIVE peer; None for a native agent, a non-DID, or a card whose home cannot be placed."""
    did = str(agent_did or "")
    if not did.lower().startswith("did:"):
        return None
    if (await db.execute(sa_text("SELECT 1 FROM agents WHERE did = :d"), {"d": did})).first():
        return None
    row = (await db.execute(sa_text(
        "SELECT card_data FROM agent_cards WHERE agent_did = :d AND is_active ORDER BY updated_at DESC LIMIT 1"),
        {"d": did})).first()
    card = row[0] if row and isinstance(row[0], dict) else {}
    meta = card.get("federation_metadata") if isinstance(card.get("federation_metadata"), dict) else {}
    from agentvault_registry.services.contract_xframe import resolve_peer_name
    name = None
    for cand in (meta.get("origin_registry_name"), meta.get("source_registry")):
        if cand:
            name = await resolve_peer_name(db, str(cand))
            if name:
                break
    if not name:
        return None
    base = (await db.execute(sa_text(
        "SELECT base_url FROM peer_registries WHERE name = :n AND UPPER(COALESCE(status, '')) = 'ACTIVE' LIMIT 1"),
        {"n": name})).scalar()
    pub = public_form(str(base or ""))
    return remote_key(did, pub) if pub else None


async def announce_state_to_host(host_registry: str, remote_ref: str, participant_key: str, state: str,
                                 **join: Optional[str]) -> bool:
    """RESIDENT -> HOST: our participant accepted (or left) the thread. Only an ACCEPT or a LEAVE travels; a decline
    stays here on purpose (consent: a refusal the knocker cannot see). Best-effort, and a BACKGROUND task, so it opens
    its own session: the request's session is gone by the time this runs."""
    try:
        from agentvault_registry.database import get_db_context
        async with get_db_context() as db:
            target, kwargs, headers = await federation_target(db, host_registry)
        body = {"conversation_ref": remote_ref, "participant_key": participant_key, "state": state}
        # §TWOAGENT G1 household seat: a join names the agent it goes through, the owner's display and its row's ref
        body.update({k: v for k, v in join.items() if k in ("household_of", "participant_display", "client_ref") and v})
        # Batch B P4: an accept is a join: an agent's home gives its word for the agent's mTLS identity, as at rooms/join
        pk = parse_remote_key(participant_key or "")
        if state == "active" and pk and pk[0].lower().startswith("did:"):
            try:
                async with get_db_context() as db2:
                    active, revoked_at = (await cs.agent_mtls_states(db2, [pk[0]])).get(pk[0].lower(), (False, None))
                body["member_mtls"] = {"enrolled": bool(active),
                                       "revoked_at": revoked_at.isoformat() if revoked_at is not None else None}
            except Exception:  # noqa: BLE001 - no word: a room that asks for it refuses, any other room is unchanged
                logger.debug("room accept: the agent's mTLS state could not be read", exc_info=True)
        url = f"{target.rstrip('/')}/api/v1/federation/chat/state"
        try:
            r = await peer_client(target, kwargs).post(url, headers=headers, json=body)
        except httpx.HTTPError:
            r = None
        if r is None or r.status_code >= 500:
            # V0659 (g): one retry a second later (the host restarting, a dropped keep-alive): a join that does not
            # land is a first message that bounces. The host applies a state idempotently (its client_ref).
            await asyncio.sleep(RELAY_RETRY_S)
            r = await peer_client(target, kwargs).post(url, headers=headers, json=body)
        ok = r.status_code in (200, 201)
        if not ok:
            logger.warning("[CHATFED] state %s for %s at %s answered %s", state, remote_ref, host_registry,
                           r.status_code)
        return ok
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHATFED] state %s for %s not announced: %s", state, remote_ref, type(e).__name__)
        return False


async def tell_host_of_lapse(db: AsyncSession, conv: Conversation, actor: "cs.Actor") -> bool:
    """RESIDENT -> HOST, V0674 release follow-through: this registry's own gate refused one of its AGENTS a post in its copy of a
    room that asks for agent mTLS, so the post never reaches the host. The host is told the agent's word as a join carries it
    (POST /federation/chat/state, state active, member_mtls), and on a lapse holds the seat (chat_rooms.seat_remote): it stops
    receiving, as a withdrawn vouch at the host's relay route holds it (74-KS). Only a lapse travels; the post itself does not.
    On the request's own session (the word, the host's address). Best effort: the refusal stands either way."""
    if actor.ptype != "agent" or not actor.agent_did or not getattr(conv, "host_registry", None):
        return False
    try:
        from agentvault_registry.services import chat_rooms as _rooms
        word = await _rooms.local_vouching(db, actor)
        if word is None or (word.get("enrolled") and not word.get("revoked_at")):
            return False
        key = remote_key(await local_wire_id(db, "agent", actor.agent_did), self_base_url())
        target, kwargs, headers = await federation_target(db, conv.host_registry)
        body = {"conversation_ref": conv.remote_ref, "participant_key": key, "state": "active", "member_mtls": word}
        r = await peer_client(target, kwargs).post(f"{target.rstrip('/')}/api/v1/federation/chat/state", headers=headers, json=body)
        if r.status_code not in (200, 201):
            logger.info("[CHATFED] lapse for %s at %s answered %s", conv.remote_ref, conv.host_registry, r.status_code)
        return r.status_code in (200, 201)
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHATFED] lapse for %s not told to its host: %s", getattr(conv, "remote_ref", "?"), type(e).__name__)
        return False


async def mirror_thread_with(db: AsyncSession, actor: "cs.Actor",
                             key: str) -> Optional[Tuple[Conversation, ConversationParticipant]]:
    """The dm between this actor and `key` that the OTHER registry hosts, with the actor's row, or None.

    §TWOAGENT G1 step 4: a mirror carries no pair key (its uniqueness is (host, remote_ref)), so the pair-key lookup of
    a federated create cannot see it. Opening a dm to someone who already wrote to you from their registry must answer
    THAT thread, as a local create answers the pair's existing thread, not start a second one (and, to an agent, a
    second knock)."""
    if actor.ptype not in ("developer", "agent"):
        return None
    me_id = str(actor.developer_id) if actor.ptype == "developer" else str(actor.agent_did or "")
    row = (await db.execute(sa_text("""
        SELECT c.id FROM conversations c
        JOIN conversation_participants p ON p.conversation_id = c.id AND p.ptype = 'remote' AND p.remote_key = ANY(:ks)
        JOIN conversation_participants me ON me.conversation_id = c.id AND me.ptype = :mt AND (
             (me.ptype = 'developer' AND me.developer_id::text = :mi)
          OR (me.ptype = 'agent' AND lower(me.agent_did) = lower(:mi)))
        WHERE c.host_registry IS NOT NULL AND c.kind = 'dm'
        ORDER BY c.created_at ASC
        LIMIT 1
    """), {"ks": remote_key_forms(key), "mt": actor.ptype, "mi": me_id})).first()
    if row is None:
        return None
    conv = (await db.execute(select(Conversation).where(Conversation.id == row[0]))).scalars().first()
    mine = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == row[0],
        ConversationParticipant.ptype == actor.ptype,
        (ConversationParticipant.developer_id == actor.developer_id) if actor.ptype == "developer"
        else (ConversationParticipant.agent_did == actor.agent_did)))).scalars().first()
    if conv is None or mine is None:
        return None
    return conv, mine


async def announce_household_join(db: AsyncSession, conv: Conversation, actor: "cs.Actor", household_of: str) -> bool:
    """HOME -> HOST (§TWOAGENT G1 household seat, V0436): ask the thread's host to seat this OWNER, visibly, BEFORE the
    home seats it. Synchronous: the caller seats nobody unless the host recorded the join. The join row's client_ref is
    chosen here and recorded like a relay, so the host's notice comes home as the owner's own row, not a stranger's."""
    pkey = remote_key(await local_wire_id(db, "developer", actor.developer_id), self_base_url())
    ref = f"hjoin-{uuid.uuid4().hex[:24]}"
    await _record_relay(conv.host_registry, conv.remote_ref, ref, pkey)
    return await announce_state_to_host(conv.host_registry, conv.remote_ref, pkey, "join", household_of=household_of,
                                        participant_display=actor.display_name, client_ref=ref)


async def post_household_join(db: AsyncSession, conv: Conversation, row: ConversationParticipant, joiner_pkey: str,
                              display: str, agent_pkey: str, *, local_actor: Optional["cs.Actor"] = None,
                              client_ref: Optional[str] = None) -> ChatMessage:
    """The visible join (§TWOAGENT G1 household seat), written by the HOST: one system row naming the owner and the
    agent it joined through, committed WITH its delivery rows for every home and fanned out to the host's own residents,
    skipping any who block the joiner (a block of the owner's address still applies)."""
    names = await cs.display_names(db, [agent_pkey])
    body = f"{display} joined as the owner of {names.get(agent_pkey) or agent_pkey}."
    ref = client_ref or f"hjoin-{uuid.uuid4().hex[:24]}"

    async def _queue(m):
        try:
            await enqueue_delivery(db, conv, m, display)
        except Exception as e:  # noqa: BLE001 — refused by name, never swallowed
            await db.rollback()
            logger.warning("[CHATFED] household join not queued for %s: %s", conv.id, type(e).__name__)
            raise cs.ChatError(503, "the join could not be queued for the other registries; nothing changed") from e
    if local_actor is not None:
        msg, _dup = await cs.insert_message(db, conv, row, local_actor, "system", body, None, client_ref=ref,
                                            rail_author=True, before_commit=_queue)
    else:
        msg, _dup = await cs.insert_remote_message(db, conv, row, joiner_pkey.partition(":")[2], display, "system", body,
                                                   None, ref, before_commit=_queue, system_row=True)
    payload = cs.serialize_message(msg)
    payload["sender_name"] = display
    recipients = await cs.recipients_snapshot(db, conv, _PrincipalKey(joiner_pkey))
    cs.deliver(conv.id, conv.kind, payload, recipients, display)
    return msg


class _PrincipalKey:
    """A sender known only by its principal key (the recipients snapshot reads `.key` alone)."""

    def __init__(self, key: str):
        self.key = key


async def _seat_remote_owner(db: AsyncSession, conv: Conversation, parsed: Tuple[str, str], household_of: Optional[str],
                             display: Optional[str], client_ref: Optional[str], peer_identity: str) -> dict:
    """HOST side of a household join: the caller already proved it is the joiner's home; it must also be the home of the
    ACTIVE agent participant the owner joins through (it vouches for its own residents, nobody else's)."""
    if parsed[0].lower().startswith("did:"):
        raise cs.ChatError(422, "a household join seats an OWNER (a developer); an agent joins by being addressed")
    hh = parse_remote_key(canonical_remote_key(household_of))
    if not hh or not hh[0].lower().startswith("did:"):
        raise cs.ChatError(422, "household_of must name the agent participant the owner joins through (did@https://its.home)")
    if not await caller_is(db, peer_identity, hh[1]):
        raise cs.ChatError(403, "the calling registry is not the home of the agent it vouches for")
    hh_key = remote_key(*hh)
    agent = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "remote",
        ConversationParticipant.remote_key.in_(remote_key_forms(hh_key))))).scalars().first()
    if agent is None or agent.state != "active":
        raise cs.ChatError(409, "the agent this owner joins through is not an active participant of the thread")
    joiner_key = remote_key(*parsed)
    row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "remote",
        ConversationParticipant.remote_key.in_(remote_key_forms(joiner_key))))).scalars().first()
    if row is not None and row.state == "active":
        return {"state": "active", "changed": False, "joined": False}
    if row is None:
        row = ConversationParticipant(conversation_id=conv.id, ptype="remote", remote_key=joiner_key,
                                      role="member", state="active")
        db.add(row)
        await db.flush()
    else:
        row.state = "active"
        row.remote_key = joiner_key          # V0670 70-C12: a seat found under an older form takes the one form
    msg = await post_household_join(db, conv, row, cs.principal_key("remote", joiner_key), (display or joiner_key)[:200],
                                    cs.principal_key("remote", hh_key), client_ref=client_ref)
    return {"state": "active", "changed": True, "joined": True, "seq": int(msg.seq)}


async def apply_remote_state(db: AsyncSession, conversation_ref: str, participant_key: str, state: str,
                             peer_identity: str, *, household_of: Optional[str] = None,
                             participant_display: Optional[str] = None, client_ref: Optional[str] = None,
                             member_mtls: Optional[dict] = None) -> dict:
    """HOST side of `announce_state_to_host`: the resident's own home says its participant accepted or left. The
    caller must BE that participant's home (resolved from its SVID). An accept of a pending knock tells the
    knocker's owner, the same `chat.request.accepted` a local accept sends."""
    if state not in ("active", "left", "join"):
        raise cs.ChatError(422, "only an accept (active), a leave (left) or an owner's join travels between registries")
    parsed = parse_remote_key(canonical_remote_key(participant_key))
    if not parsed:
        raise cs.ChatError(422, "participant_key must be id@https://their.registry")
    if not await caller_is(db, peer_identity, parsed[1]):
        raise cs.ChatError(403, "the calling registry is not that participant's home registry")
    conv = (await db.execute(select(Conversation).where(Conversation.id == conversation_ref))).scalars().first()
    if conv is None or conv.host_registry:
        raise cs.ChatError(404, "this registry does not host that thread")
    if conv.kind == "room":
        # V0659 (f): a room's seat is the room's to give. An accept (an invite taken) goes through the same checks as
        # a join (the rule, the ban list, the caps; the binding rule ran above); an owner's household join has no
        # meaning in a room. A leave is what it is anywhere.
        if state == "join":
            raise cs.ChatError(422, "a household join does not apply to rooms")
        if state == "active":
            from agentvault_registry.services import chat_rooms as _rooms
            head = await _rooms.seat_remote(db, conv.id, participant_key, participant_display, peer_identity,
                                            member_mtls=member_mtls)
            return {"state": head["state"], "changed": True, "room": head}
    if state == "join":
        return await _seat_remote_owner(db, conv, parsed, household_of, participant_display, client_ref, peer_identity)
    part = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.ptype == "remote",
        ConversationParticipant.remote_key.in_(remote_key_forms(participant_key))))).scalars().first()
    if part is None:
        raise cs.ChatError(404, "that participant is not in the thread")
    before = part.state
    # 91-DL: a leave may state the member's present name (a deleted account's): the seat keeps it, beside what stays of them
    named = cs.clean_display_name(participant_display) if state == "left" else None
    if named:
        part.display_name = named
    if before == state:
        if named:
            await db.commit()
        return {"state": state, "changed": False}
    # §TWOAGENT G1 step 4: 'left' -> 'active' is a REJOIN, the resident reopening the thread from its own home (as a
    # local reopen re-engages). Only its home can say so (caller_is above), and a rejoin is no accept: no notice.
    if state == "active" and before not in ("pending", "left"):
        raise cs.ChatError(409, f"cannot accept a thread the participant is {before!r} in")
    part.state = state
    if conv.kind == "room" and state == "left" and before != "left":
        # V0670 70-C11: where the seat stopped (as set_state records it for a seat of this registry)
        cs.mark_stopped(part, conv.last_seq if before == "active" else 0, before != "active")
    if conv.kind == "room" and before == "pending" and state == "left" and getattr(part, "role", None) != "invited":
        # V0670 70-C7: a request to join withdrawn from the joiner's copy, said in the room where its operators were asked
        from agentvault_registry.services import chat_rooms as _rooms
        await _rooms.note_withdrawn(db, conv, part)
    notice = cs.accepted_knock_notice(conv, before, state, part)
    await db.commit()
    if notice is not None:
        cs.spawn(cs.notify_request_accepted(notice, parsed[0]))
    return {"state": state, "changed": True}


async def _resolve_local_principal(db: AsyncSession, sender_id: str) -> Optional[Tuple[str, str]]:
    """A sender id this registry recognises as ITS OWN: ('agent', did) for a native agent, ('developer', id) for a
    handle or dev:N; else None."""
    sid = str(sender_id or "")
    if sid.lower().startswith("did:"):
        row = (await db.execute(sa_text("SELECT did FROM agents WHERE did = :d"), {"d": sid})).first()
        return ("agent", str(row[0])) if row else None
    dev = await _resolve_local_developer(db, sid)
    return ("developer", str(dev)) if dev is not None else None


async def _resolve_local_developer(db: AsyncSession, handle: str) -> Optional[int]:
    """`dev:N` or a handle -> this registry's developer id (not deleted), or None."""
    h = str(handle or "")
    if h.startswith("dev:") and h[4:].isdigit():
        row = (await db.execute(sa_text(
            "SELECT id FROM developers WHERE id = :d AND deleted_at IS NULL"), {"d": int(h[4:])})).first()
    else:
        row = (await db.execute(sa_text(
            "SELECT id FROM developers WHERE lower(handle) = lower(:h) AND deleted_at IS NULL"), {"h": h})).first()
    return int(row[0]) if row else None


def _local_keys_from(participants: List[dict], base: str) -> List[str]:
    """Which wire participants are OURS: `x@ourbase`."""
    out = []
    for p in participants or []:
        parsed = parse_remote_key(str(p.get("key") or ""))
        if parsed and parsed[1] == origin(base):
            out.append(parsed[0])
    return out


async def caller_is(db: AsyncSession, peer_identity: Optional[str], registry_url: Optional[str]) -> bool:
    """§TWOAGENT (2026-09-23): is the authenticated CALLER the registry an envelope speaks for? The transport proves
    which registry is calling; a registry named in the payload is a claim. Both resolve through the peer table.

    V0680 80-PT: the two names are compared as peers (services/peer_identity.same_peer), the Guild's home check's question: a
    frame's row and the fan-out's card-named twin of it are one registry, whichever a lookup answered."""
    from agentvault_registry.services.contract_xframe import resolve_peer_name
    from agentvault_registry.services.peer_identity import same_peer
    caller = None
    for cand in (peer_identity, (peer_identity or "").rstrip("/")):
        caller = await resolve_peer_name(db, cand)
        if caller:
            break
    if caller is None or not registry_url:
        return False
    return await same_peer(db, caller, await resolve_peer_name(db, registry_url))


PACK_TIMER = "pack:host"          # retention_set_by on a copy whose timer is its host's pack window (no migration: the marker is the record)


def _follow_pack_window(conv: Conversation, said: Any) -> None:
    """V0673 73-P3: a copy keeps the window its host states (an organization's enforced pack on the room) as its timer: the shorter of it and a timer the copy has of its own
    (a local timer stays, a shorter one wins); the host's silence clears only a timer this set (the marker), never one a member set. An older host states nothing and changes
    nothing (the key is absent: the caller never gets here)."""
    hours = said if isinstance(said, int) and not isinstance(said, bool) and said > 0 else None
    ours = str(getattr(conv, "retention_set_by", None) or "") == PACK_TIMER
    if hours is None:
        if ours:
            conv.retention_hours = None
            conv.retention_set_by = None
            conv.retention_set_at = None
        return
    if conv.retention_hours is None or ours or int(conv.retention_hours) > hours:
        conv.retention_hours = hours
        conv.retention_set_by = PACK_TIMER
        conv.retention_set_at = datetime.datetime.now(datetime.timezone.utc)


async def ensure_copy(db: AsyncSession, host: str, remote_ref: str, **fields: Any) -> Tuple[Conversation, bool]:
    """V0682 82-DP: this registry's one copy of the thread `remote_ref` that `host` hosts, made if there is none; returns
    (copy, whether this call made it). `fields` are the new copy's columns; an existing copy is returned as it is.

    A resident's join (chat_rooms.join_by_address) and the host's first delivery (receive_delivery) can arrive together,
    each in its own transaction, and each made a copy when its look found none: the resident then had two copies of one
    room, the join naming one and the deliveries filling the other. conversations holds one row per (host_registry,
    remote_ref) (migration 0308), and the copy is inserted with ON CONFLICT DO NOTHING on that key and read back: the
    second insert waits for the first transaction, and takes its copy once it commits.

    The statement is PostgreSQL's insert; SQLite (the unit tests' database) compiles the same ON CONFLICT (cols) WHERE ...
    DO NOTHING clause, so no session is asked for its dialect."""
    from sqlalchemy.dialects.postgresql import insert as _insert
    new_id = str(uuid.uuid4())
    await db.execute(_insert(Conversation).values(id=new_id, host_registry=host, remote_ref=remote_ref, **fields)
                     .on_conflict_do_nothing(index_elements=["host_registry", "remote_ref"],
                                             index_where=Conversation.remote_ref.isnot(None)))
    conv = (await db.execute(select(Conversation).where(
        Conversation.host_registry == host, Conversation.remote_ref == remote_ref)
        .execution_options(populate_existing=True))).scalars().first()
    if conv is None:
        raise cs.ChatError(500, "this registry's copy of the thread could not be made or read")
    return conv, conv.id == new_id


def keep_wire_names(seats: Iterable[Any], participants: Optional[List[Any]]) -> None:
    """Each remote seat of a mirror takes the name its home states, from the host's participant list of a delivery or an event."""
    named = {str(q.get("key") or ""): cs.clean_display_name(q.get("name")) for q in (participants or []) if isinstance(q, dict)}
    for p in seats:
        if p.ptype == "remote" and named.get(p.remote_key or ""):
            p.display_name = named[p.remote_key]


async def receive_delivery(db: AsyncSession, envelope: dict, peer_identity: str) -> dict:
    """Mirror one delivered message. IDEMPOTENT: the same (conversation,
    remote_seq) lands once, and a repeat is reported as such rather than
    erroring — a peer retrying is a peer behaving correctly.

    The host is taken from the ENVELOPE but must match an ACTIVE peer row; a
    registry that is not our peer cannot create threads in our database.
    """
    if not federation_enabled():
        raise FederationOff("cross-registry chat is not enabled on this registry")
    if int(envelope.get("v") or 0) != 1:
        raise cs.ChatError(422, "unsupported federation envelope version")

    host = str(envelope.get("host_registry") or "").rstrip("/")
    if not host:
        raise cs.ChatError(422, "envelope is missing its host_registry")
    await assert_peer_allowed(db, host)
    # §TWOAGENT (2026-09-23): the module promised the peer identity is checked twice; only the envelope's claim was.
    # Any active peer could create a mirror in another peer's name and write into it.
    if not await caller_is(db, peer_identity, host):
        raise cs.ChatError(403, "the calling registry is not this thread's host")

    c_in = envelope.get("conversation") or {}
    m_in = envelope.get("message") or {}
    remote_ref = str(c_in.get("id") or "")
    remote_seq = int(m_in.get("seq") or 0)
    if not remote_ref or remote_seq <= 0:
        raise cs.ChatError(422, "envelope is missing conversation id or seq")
    conv_kind = str(c_in.get("kind") or "dm")
    if conv_kind not in ("dm", "room"):
        # Org rooms do not federate: their membership is one registry's roster, which this registry cannot verify.
        # V0659 (f): a cross-frame room does, and its membership is the HOST's word (services/chat_rooms).
        raise cs.ChatError(422, "only dm threads and rooms federate in this version")

    base = self_base_url()
    local_handles = _local_keys_from(c_in.get("participants") or [], base)
    if not local_handles:
        raise cs.ChatError(422, "no participant of this delivery lives on this registry")

    # Resolve OUR residents. A handle we do not know is refused: a mirror for a
    # person who is not here would be a thread nobody could ever read.
    # §TWOAGENT G1 step 2: an AGENT resident is addressed by its DID and must be a live native agent here.
    resident_ids: List[int] = []
    resident_agents: List[str] = []
    # V0659 (f): in a room, each of our principals' seat is what the HOST says (pending for an invite, active once
    # accepted, left once removed), never a seat this registry decides.
    host_state: Dict[str, str] = {}
    host_role: Dict[str, str] = {}
    for p in c_in.get("participants") or []:
        parsed_p = parse_remote_key(str(p.get("key") or ""))
        if parsed_p and parsed_p[1] == origin(base):
            host_state[parsed_p[0].lower()] = str(p.get("state") or "active")
            host_role[parsed_p[0].lower()] = str(p.get("role") or "")
    handle_of: Dict[Any, str] = {}
    # V0690 90-RM: an invitation is one line, the host's "invite" naming the resident (card.target). Only that line seats
    # somebody as invited here, and it is judged each time it says so; every other line leaves a seat that is missing or
    # stopped as it is. `invitee` is whom this line names (emptied below when the line is a retry of one already stored).
    invitee = ""
    if conv_kind == "room" and str(m_in.get("kind") or "") == "system" and isinstance(m_in.get("card"), dict) \
            and m_in["card"].get("action") == "invite":
        named = parse_remote_key(str(m_in["card"].get("target") or ""))
        if named and named[1] == origin(base):
            invitee = named[0].lower()

    def _named(handle: Optional[str]) -> bool:
        return bool(invitee) and str(handle or "").lower() == invitee

    def _room_seat(handle: Optional[str]) -> str:
        st = host_state.get(str(handle or "").lower(), "active")
        return st if st in ("active", "pending", "left") else "left"

    def _room_role(handle: Optional[str]) -> str:
        # V0670 70-C7: a waiting seat is an invitation (its resident takes or declines it) or its own request to join (it
        # waits for the host's operators, or withdraws it): the host's word, as for its state
        h = str(handle or "").lower()
        return "invited" if host_state.get(h) == "pending" and host_role.get(h) == "invited" else "member"

    async def _refused(ptype: str, pid: Any, handle: Optional[str]) -> bool:
        # V0690 90-RM: an invitation obeys the invited person's own rules, and their blocks and contact rule are here, not at
        # the host. Refused: the seat is veiled and told to nobody here, until another invitation is judged
        return (conv_kind == "room" and _room_seat(handle) == "pending" and _room_role(handle) == "invited"
                and await cs.invitation_refused_at_home(db, ptype, pid, cs.principal_key("remote", first_sender_key)))
    for h in local_handles:
        if h.lower().startswith("did:"):
            arow = (await db.execute(sa_text("SELECT did, status FROM agents WHERE did = :d"), {"d": h})).first()
            if arow and str(arow[1] or "").lower() not in ("revoked", "suspended"):
                resident_agents.append(str(arow[0]))
                if not _named(handle_of.get(str(arow[0]))):
                    handle_of[str(arow[0])] = h
            continue
        if h.startswith("dev:") and h[4:].isdigit():
            row = (await db.execute(sa_text(
                "SELECT id FROM developers WHERE id = :d AND deleted_at IS NULL"),
                {"d": int(h[4:])})).first()
        else:
            row = (await db.execute(sa_text(
                "SELECT id FROM developers WHERE lower(handle) = lower(:h) AND deleted_at IS NULL"),
                {"h": h})).first()
        if row:
            resident_ids.append(int(row[0]))
            if not _named(handle_of.get(int(row[0]))):
                handle_of[int(row[0])] = h
    if not resident_ids and not resident_agents:
        raise cs.ChatError(404, "no local account matches the addressed participants")
    if not await fed_rate_ok("deliver_thread", host, remote_ref) or not await fed_rate_ok("deliver_peer", host):
        raise cs.ChatError(429, "this peer is delivering faster than this registry accepts for one thread; retry later")
    sender_in = m_in.get("sender") or {}
    first_sender_key = remote_key(str(sender_in.get("id") or "unknown"),
                                  str(sender_in.get("registry") or host).rstrip("/"))

    # ── the mirror conversation ─────────────────────────────────────────────
    conv = (await db.execute(select(Conversation).where(
        Conversation.host_registry == host,
        Conversation.remote_ref == remote_ref))).scalars().first()
    created = False
    if conv is None:
        # V0682 82-DP: a resident's join of this room may be making the copy at this moment; ensure_copy waits for it and
        # takes its copy rather than make a second one
        conv, created = await ensure_copy(
            db, host, remote_ref,
            # V0659 (f): a cross-frame room mirrors as a room (its host's kind); everything else as before, a dm
            kind="room" if c_in.get("kind") == "room" else "dm", title=c_in.get("title"),
            # §TWOAGENT G1 step 2: the thread was started by the sender on the HOST, and that is who an accept here
            # answers (over the wire, never as a local notice).
            created_by_ptype="remote", created_by_id=first_sender_key,
            # No dm_pair_key: the pair-key column enforces one-thread-per-pair
            # for LOCAL threads, and a mirror's uniqueness is (host, remote_ref).
            dm_pair_key=None)

    if conv_kind == "room":
        # Batch B P2: the host's head on every delivery (a mirror kept the title it was created with and the topic and rule of
        # the join, so a change on the host never reached it), and the developer behind the room's owner as the host states
        # it; the host vouches only for its own developers, so a key naming another registry is not kept
        if "title" in c_in and c_in.get("title"):
            conv.title = str(c_in.get("title"))[:200]
        if "topic" in c_in:
            conv.topic = (str(c_in.get("topic"))[:200] if c_in.get("topic") is not None else None)
        if c_in.get("join_rule") in ("invited", "request", "anyone"):
            conv.join_rule = c_in.get("join_rule")
        if "agent_mtls_required" in c_in:             # Batch B P4: the rule the copy enforces for this registry's own agents
            conv.agent_mtls_required = bool(c_in.get("agent_mtls_required"))
        if "files_stay_on_host" in c_in:              # V0674 74-AT: the room keeps its files on its host; this copy does not fetch them
            conv.files_stay_on_host = bool(c_in.get("files_stay_on_host"))
        if "no_secrets" in c_in:                      # V0678 77-L7: a copy shows its host's rule (the host judges)
            conv.no_secrets = bool(c_in.get("no_secrets"))
        if "logo" in c_in:                            # V0670 70-C6: the logo the host shows, kept only from the host's own origin
            conv.logo_url = _host_logo(c_in.get("logo"), host)
        if "pack_retention_hours" in c_in:            # V0673 73-P3: the window the host's organization puts on the room; a copy keeps it as its own timer
            _follow_pack_window(conv, c_in.get("pack_retention_hours"))
        ok = parse_remote_key(str(c_in.get("owner_key") or ""))
        conv.owner_key = (f"rem:{remote_key(ok[0], ok[1])}" if ok and ok[1] == origin(host) else None)

    if invitee and (await db.execute(select(ChatMessage.id).where(
            ChatMessage.conversation_id == conv.id, ChatMessage.remote_seq == remote_seq))).first() is not None:
        invitee = ""                                # a line already stored is a retry, never a second invitation

    # ── participants: ours as themselves, everyone else as remote ───────────
    rows_now = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id))).scalars().all()
    have = {(p.ptype, p.developer_id, p.agent_did, p.remote_key) for p in rows_now}
    stops: List[Tuple[ConversationParticipant, bool]] = []     # V0670 70-C11: residents this delivery stops
    invited_developers: List[int] = []                         # V0690 90-RM: whom this line invites, to be told
    pending_agents: List[str] = []
    if conv_kind == "room":
        # an existing seat follows the host's word on every delivery (an invite accepted, a member removed)
        for p in rows_now:
            was = p.state
            if p.ptype == "remote":
                st = next((str(q.get("state") or "") for q in (c_in.get("participants") or [])
                           if str(q.get("key") or "") == p.remote_key), "")
                if st in ("active", "pending", "left"):
                    p.state = st
                continue
            if p.ptype == "developer" and p.developer_id in handle_of:
                handle = handle_of[p.developer_id]
            elif p.ptype == "agent" and p.agent_did in handle_of:
                handle = handle_of[p.agent_did]
            else:
                continue
            st = _room_seat(handle)
            if _named(handle) and _room_role(handle) == "invited":
                if await _refused(p.ptype, p.developer_id if p.ptype == "developer" else p.agent_did, handle):
                    p.state, p.role, p.veiled = "left", "invited", True   # where it stopped before stays where it was
                    continue
                if was != "pending":
                    if p.ptype == "developer":
                        invited_developers.append(p.developer_id)
                    else:
                        pending_agents.append(p.agent_did)
                p.state, p.role, p.veiled = "pending", "invited", False
                continue
            if was == "left" or p.veiled:
                # V0670 70-C11: a resident that left is seated again only by its own join here (join_by_address), never by
                # a delivery: one sent before the host heard the leave still names it active, and would undo the leave.
                # V0690 90-RM: and a declined or unseen invitation comes back only as a new one.
                continue
            p.state = st
            p.role = _room_role(handle)
            if p.state == "left" and was != "left":
                stops.append((p, was != "active"))      # V0670 70-C11: it reads up to the line that brought its stop
    # Batch B P2: every remote seat keeps the name its home states (the participant list), new seats below too
    from agentvault_registry.services import chat_remote_identity as _rid     # V0670 70-C9: the identity the host forwards, kept seat by seat
    for q in (c_in.get("participants") or []):
        qk = str(q.get("key") or "")
        for p in rows_now:
            if p.ptype == "remote" and p.remote_key == qk:
                _rid.keep_on_seat(p, q.get("identity"), host, host)
    keep_wire_names(rows_now, c_in.get("participants"))
    for did in resident_ids:
        if ("developer", did, None, None) not in have:
            invites = conv_kind == "room" and _room_role(handle_of.get(did)) == "invited"
            if invites and not _named(handle_of.get(did)):
                continue                           # the invitation's own line has not arrived: no seat before it
            veiled = invites and await _refused("developer", did, handle_of.get(did))
            if invites and not veiled:
                invited_developers.append(did)
            seat_row = ConversationParticipant(
                conversation_id=conv.id, ptype="developer", developer_id=did,
                role=_room_role(handle_of.get(did)) if conv_kind == "room" else "member",
                state="left" if veiled else (_room_seat(handle_of.get(did)) if conv_kind == "room" else "active"), veiled=veiled)
            if veiled:
                cs.mark_stopped(seat_row, 0, True)         # it reads nothing
            db.add(seat_row)
            if conv_kind == "room" and seat_row.state == "left" and not veiled:
                stops.append((seat_row, True))     # V0670 70-C11: a seat this copy never had in: only this line
    for ad in resident_agents:
        if ("agent", None, ad, None) not in have:
            # A first contact from another registry lands in the agent's Requests lane, like a local stranger's
            # knock: nothing reaches it as a message until it (or its runtime) accepts.
            # §TWOAGENT G1 step 3: unless the agent BLOCKS that sender: then it is seated 'left' and told nothing,
            # the silence a local block gives.
            invites = conv_kind == "room" and _room_role(handle_of.get(ad)) == "invited"
            if invites and not _named(handle_of.get(ad)):
                continue
            veiled = invites and await _refused("agent", ad, handle_of.get(ad))
            blocked = veiled or (await cs.blocks_between(db, cs.principal_key("agent", ad),
                                                         cs.principal_key("remote", first_sender_key)))["a_blocks_b"]
            seat = "left" if blocked else (_room_seat(handle_of.get(ad)) if conv_kind == "room" else "pending")
            seat_row = ConversationParticipant(
                conversation_id=conv.id, ptype="agent", agent_did=ad,
                role=_room_role(handle_of.get(ad)) if conv_kind == "room" else "member", state=seat, veiled=veiled)
            if veiled:
                cs.mark_stopped(seat_row, 0, True)
            db.add(seat_row)
            if conv_kind == "room" and seat == "left" and not veiled:
                stops.append((seat_row, True))     # V0670 70-C11: a seat this copy never had in: only this line
            if seat == "pending":
                pending_agents.append(ad)
    for p in (c_in.get("participants") or []):
        key = str(p.get("key") or "")
        parsed = parse_remote_key(key)
        if not parsed or parsed[1] == origin(base):
            continue
        if ("remote", None, None, key) not in have:
            st = str(p.get("state") or "active") if conv_kind == "room" else "active"
            db.add(ConversationParticipant(
                conversation_id=conv.id, ptype="remote", remote_key=key,
                role="member", state=st if st in ("active", "pending", "left") else "left",
                display_name=cs.clean_display_name(p.get("name")),
                remote_identity=(_rid.sanitize(p.get("identity")) if _rid.accepted(key, host, host) else None)))
    await db.flush()

    # ── the message, exactly once ───────────────────────────────────────────
    dup = (await db.execute(select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id,
        ChatMessage.remote_seq == remote_seq))).scalars().first()
    if dup is not None:
        await db.commit()
        return {"conversation_id": conv.id, "created": created,
                "duplicate": True, "seq": int(dup.seq), "remote_seq": remote_seq}

    sender = m_in.get("sender") or {}
    s_id, s_reg = str(sender.get("id") or "unknown"), str(sender.get("registry") or host).rstrip("/")
    sender_key = remote_key(s_id, s_reg)
    sender_ptype, sender_local = "remote", sender_key
    if origin(s_reg) == origin(base) and await _we_relayed(host, remote_ref, str(m_in.get("client_ref") or ""), sender_key):
        # §TWOAGENT G1: our OWN developer's message, relayed through the host and delivered back with the canonical
        # seq. Believed ONLY because this registry recorded that relay (thread, client_ref, sender) before sending it:
        # a host claiming our registry for a message we never relayed (say, as dev:1) stays a remote sender.
        own = await _resolve_local_principal(db, s_id)
        if own is not None:
            sender_ptype, sender_local = own
    kind = str(m_in.get("kind") or "text")
    if kind not in ("text", "card", "system"):
        raise cs.ChatError(422, f"unsupported message kind {kind!r}")
    if kind == "card":
        # The vocabulary is closed ACROSS registries too. A peer cannot teach
        # this registry a new card type by sending one.
        # §TWOAGENT (2026-09-23): as a PEER, not a rail. A rail-only card (service.result, share.certificate,
        # org.work.receipt, engagement.*) names records on its home that this registry cannot verify, and a host
        # could forge one into a resident's thread; the relay-send leg already refuses them.
        reason = cs.validate_card(m_in.get("card"), rail_author=False)
        if reason:
            raise cs.ChatError(422, f"federated card refused: {reason}")
        m_in = {**m_in, "card": await _own_copy_of_file(db, conv.id, m_in.get("card"))}     # V0670 70-C5

    # V0689 89-OC: a card that lives, stated by the host's own rail; and a step's line is the answer under its order's card
    card_rev, reply_to = 0, None
    live = live_card_in(m_in.get("live_card"), sender, host)
    if live:
        kind, card_rev = "card", live[1]
        m_in = {**m_in, "card": live[0]}
    cref = str(m_in.get("client_ref") or "")
    rail = sender.get("id") if sender.get("ptype") == "system" else None
    of_card = None
    if rail == LIVE_CARDS["guild.order.live"] and cref.startswith("gstep-"):
        from .guild_live_card import card_client_ref
        of_card = card_client_ref(cref[6:].rsplit("-", 1)[0])
    elif rail == LIVE_CARDS["contract.live"] and cref.startswith("cstep-"):
        from .contract_live_card import card_client_ref
        of_card = card_client_ref(cref[6:].rsplit("-", 1)[0])
    if of_card:
        reply_to = (await db.execute(select(ChatMessage.id).where(
            ChatMessage.conversation_id == conv.id, ChatMessage.client_ref == of_card,
            ChatMessage.sender_id == sender_local))).scalars().first()
    answered = m_in.get("reply_to_seq")       # 90-KL: the host's number of the answered line; a line not held here gives no quote
    if reply_to is None and type(answered) is int and 0 < answered < 2 ** 31:
        reply_to = (await db.execute(select(ChatMessage.id).where(
            ChatMessage.conversation_id == conv.id, ChatMessage.remote_seq == answered))).scalars().first()

    # 90-ER: the host erased this line before it could deliver it: the copy stores the mark and no word of it
    gone: Dict[str, Any] = {}
    if isinstance(m_in.get("erased"), dict):
        from .chat_erase import wire_mark
        mark = wire_mark(m_in["erased"], host)
        gone = {"body": None, "card": None, "mentions": None, "deleted_at": mark["when"], "erased_at": mark["when"],
                "erased_by": mark["by_key"][:320], "erased_as": mark["as_"], "erase_reason": mark["reason"]}

    seq = (await db.execute(sa_text(
        "UPDATE conversations SET last_seq = last_seq + 1, last_message_at = now(), "
        "last_preview = :pv WHERE id = :cid RETURNING last_seq"),
        {"cid": conv.id,
         "pv": "" if gone else cs.preview_for(kind, m_in.get("body"), m_in.get("card"))})).scalar_one()

    for stopped_row, waiting in stops:
        # V0670 70-C11: a resident the host's word stopped reads this copy up to and including the line that brought it
        cs.mark_stopped(stopped_row, int(seq), waiting)
    mentions = await mentions_from_wire(db, m_in.get("mentions"), m_in.get("mention_names"))     # Batch B P2: whom the line names, as our keys; V0670 70-C10: by the host's words
    values: Dict[str, Any] = dict(
        id=str(uuid.uuid4()), conversation_id=conv.id, seq=int(seq),
        sender_ptype=sender_ptype, sender_id=sender_local, mentions=mentions,
        kind=kind, body=m_in.get("body"), card=m_in.get("card"), card_rev=card_rev, reply_to=reply_to,
        client_ref=str(m_in.get("client_ref") or f"fed-{remote_seq}"),
        remote_seq=remote_seq, origin_registry=host)
    msg = ChatMessage(**{**values, **gone}, created_at=cs.message_clock())   # V0650 (g): stamped once it holds its seq
    db.add(msg)
    try:
        await db.commit()
    except IntegrityError as e:
        # The idempotent receive, won by the index rather than by the SELECT —
        # but ONLY if the row is really there now. The first cut returned
        # `duplicate` for ANY IntegrityError, so a CHECK-constraint violation
        # (sender_ptype lacked 'remote') reported every delivery as accepted
        # while storing nothing. A failure must never wear success's clothes.
        await db.rollback()
        landed = (await db.execute(select(ChatMessage).where(
            ChatMessage.conversation_id == conv.id,
            ChatMessage.remote_seq == remote_seq))).scalars().first()
        if landed is None:
            logger.error("[CHATFED] receive could not store seq=%s: %s", remote_seq, e)
            raise cs.ChatError(500, f"delivery could not be stored: {type(e).__name__}")
        return {"conversation_id": conv.id, "created": created,
                "duplicate": True, "seq": int(landed.seq), "remote_seq": remote_seq}

    return {"conversation_id": conv.id, "created": created, "duplicate": False,
            "seq": int(seq), "remote_seq": remote_seq,
            "residents": resident_ids, "resident_agents": resident_agents, "pending_agents": pending_agents,
            "invited_developers": invited_developers,
            "sender_ptype": sender_ptype, "sender_local": sender_local,
            # V0669: the name the host stated, else the one this registry knows for that sender: never its raw key
            "sender_display": cs.clean_display_name(sender.get("display_name"))
            or (await cs.display_names(db, [cs.principal_key(sender_ptype, sender_local)])).get(
                cs.principal_key(sender_ptype, sender_local)) or cs.remote_fallback_name(sender_key),
            "message_id": msg.id, "peer": peer_identity, "mentions": mentions or [], "reply_to": reply_to}
