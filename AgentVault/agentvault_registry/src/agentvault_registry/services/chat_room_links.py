"""V0690 90-RM (order gwo_316d21ba3790e7a5519907c0): a link into a room hosted here that seats ONE person or agent, within
seven days.

The secret is made here, shown to its maker once and stored as its sha256 only; it travels in the body of a POST, never in
an address a server reads. A look uses nothing; the press does. At the press the maker must still be allowed to invite, a
ban wins over a link, and the rules a join obeys hold too (a full room, the certificate rule, the organization's rule on
where data may go). Unknown, used, run out, taken back, and a maker who may no longer invite all answer the same.

Somebody of another registry of this network puts the link into "Join a room" at home: their registry asks the host over
federation mTLS, for its own residents only, and keeps the copy a join keeps.
"""
from __future__ import annotations

import datetime
import hashlib
import logging
import secrets
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.models import ChatRoomInvite, Conversation, ConversationParticipant
from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs

logger = logging.getLogger(__name__)

LINK_DAYS = 7
MAX_OPEN_LINKS = 50          # open links of one room
MAKES_PER_HOUR = 20          # new links one maker makes
LOOKS_PER_HOUR = 60          # looks of one caller: a secret is not guessed, and this keeps the asking small
PRESSES_PER_HOUR = 30
DEAD = "This link does not work any more."
IN_ALREADY = "You are in this room already."
NO_LINKS_THERE = "that room's registry does not open links yet"


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _sha(secret: str) -> str:
    return hashlib.sha256(str(secret or "").encode("utf-8")).hexdigest()


def _aware(at: datetime.datetime) -> datetime.datetime:
    return at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)


async def _limit(kind: str, key: str, limit: int) -> None:
    if not await cs._rate_gate(f"{kind}:{key}", limit, 3600):
        raise cs.ChatError(429, "too many in an hour; try again later")


def _open(at: datetime.datetime):
    return (ChatRoomInvite.used_at.is_(None), ChatRoomInvite.revoked_at.is_(None), ChatRoomInvite.ends_at > at)


async def _inviter(db: AsyncSession, conversation_id: str, actor: cs.Actor) -> Tuple[Conversation, ConversationParticipant]:
    conv = await rooms._hosted_room(db, conversation_id)
    row = await cs._my_row(db, conv.id, actor)
    if not rooms.may_invite(conv, row):
        raise cs.ChatError(403, "in this room only the owner and moderators invite")
    await cs.require_room_mtls(db, conv, actor)
    return conv, row


async def make_link(db: AsyncSession, conversation_id: str, actor: cs.Actor) -> Dict[str, Any]:
    from agentvault_registry.services import chat_federation as fed
    conv, _row = await _inviter(db, conversation_id, actor)
    if conv.archived_at is not None:
        raise cs.ChatError(409, "this room is archived")
    await rooms._lock_room(db, conv)                       # the count of open links is decided one maker at a time
    now = _now()
    open_now = int((await db.execute(select(func.count()).select_from(ChatRoomInvite).where(
        ChatRoomInvite.conversation_id == conv.id, *_open(now)))).scalar() or 0)
    if open_now >= MAX_OPEN_LINKS:
        raise cs.ChatError(409, f"this room has {open_now} open links, the most one room may ({MAX_OPEN_LINKS}); take one back first")
    await _limit("roomlink-make", actor.key, MAKES_PER_HOUR)
    secret = secrets.token_urlsafe(24)                     # 192 bits
    row = ChatRoomInvite(conversation_id=conv.id, secret_sha256=_sha(secret), made_by=actor.key, made_at=now,
                         ends_at=now + datetime.timedelta(days=LINK_DAYS))
    db.add(row)
    await db.commit()
    return {"link_id": row.id, "secret": secret, "host_registry": fed.origin(fed.self_base_url()),
            "ends_at": row.ends_at.isoformat()}


async def list_links(db: AsyncSession, conversation_id: str, actor: cs.Actor) -> Dict[str, Any]:
    """The open links: the room's operators see and take back every one, another inviter their own. Never a secret."""
    conv, mine = await _inviter(db, conversation_id, actor)
    q = select(ChatRoomInvite).where(ChatRoomInvite.conversation_id == conv.id, *_open(_now()))
    if mine.role not in rooms.OPERATOR_ROLES:
        q = q.where(ChatRoomInvite.made_by == actor.key)
    found = (await db.execute(q.order_by(ChatRoomInvite.made_at.desc(), ChatRoomInvite.id))).scalars().all()
    names = await cs.display_names(db, [r.made_by for r in found]) if found else {}
    return {"links": [{"link_id": r.id, "made_by_name": names.get(r.made_by) or r.made_by, "mine": r.made_by == actor.key,
                       "made_at": _aware(r.made_at).isoformat(), "ends_at": _aware(r.ends_at).isoformat()} for r in found]}


async def take_back(db: AsyncSession, conversation_id: str, link_id: str, actor: cs.Actor) -> Dict[str, Any]:
    conv, mine = await _inviter(db, conversation_id, actor)
    row = (await db.execute(select(ChatRoomInvite).where(
        ChatRoomInvite.id == link_id, ChatRoomInvite.conversation_id == conv.id, *_open(_now())))).scalars().first()
    if row is None or (mine.role not in rooms.OPERATOR_ROLES and row.made_by != actor.key):
        raise cs.ChatError(404, "there is no such open link in this room")
    row.revoked_at = _now()
    await db.commit()
    return {"ok": True, "link_id": link_id}


async def _maker_still_invites(db: AsyncSession, conv: Conversation, made_by: str) -> bool:
    """A link is only as good as its maker: seated, allowed to invite under the owner's choice, not banned, the account or
    agent active."""
    rows = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id))).scalars().all()
    maker = next((p for p in rows if rooms._key_of_row(p) == made_by), None)
    if not rooms.may_invite(conv, maker) or await rooms._banned(db, conv.id, made_by):
        return False
    if maker.ptype == "developer":
        return await cs._developer_exists(db, maker.developer_id)
    if maker.ptype == "agent":
        arow = await cs._agent_row(db, maker.agent_did)
        return arow is not None and str(arow[1] or "").lower() not in ("revoked", "suspended")
    return False


async def _live(db: AsyncSession, secret: str, *, lock: bool = False) -> Tuple[ChatRoomInvite, Conversation]:
    """The link a secret opens and its room, or DEAD. With `lock` the room's row and the link's are held until this
    transaction ends and read again, so two presses at once decide one after the other."""
    q = select(ChatRoomInvite).where(ChatRoomInvite.secret_sha256 == _sha(secret))
    link = (await db.execute(q)).scalars().first()
    conv = None
    if link is not None:
        conv = (await db.execute(select(Conversation).where(Conversation.id == link.conversation_id))).scalars().first()
    if conv is not None and lock:
        await rooms._lock_room(db, conv)
        link = (await db.execute(q.with_for_update().execution_options(populate_existing=True))).scalars().first()
    if (link is None or conv is None or link.used_at is not None or link.revoked_at is not None or _aware(link.ends_at) <= _now()
            or conv.kind != "room" or conv.host_registry or conv.archived_at is not None
            or not await _maker_still_invites(db, conv, link.made_by)):
        raise cs.ChatError(404, DEAD)
    return link, conv


async def _refuse_banned(db: AsyncSession, conv: Conversation, key: str) -> None:
    if await rooms._banned(db, conv.id, key):
        raise cs.ChatError(403, "this room's operators removed you for good")


async def _what_a_look_says(db: AsyncSession, conv: Conversation, row: Optional[ConversationParticipant]) -> Dict[str, Any]:
    """The room's name, its topic, its owner and how many are in it. Nothing else of it."""
    owner_row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.role == "owner"))).scalars().first()
    name = None
    if owner_row is not None:                   # a room without an owner's seat answers without a name
        name = (await cs.display_names(db, [cs.part_key(owner_row)])).get(cs.part_key(owner_row))
    members = int((await db.execute(select(func.count()).select_from(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.state == "active"))).scalar() or 0)
    return {"title": conv.title, "topic": conv.topic, "owner": name, "members": members,
            "in_room": row is not None and row.state == "active"}


async def look(db: AsyncSession, actor: cs.Actor, secret: str) -> Dict[str, Any]:
    await _limit("roomlink-look", actor.key, LOOKS_PER_HOUR)
    _link, conv = await _live(db, secret)
    await _refuse_banned(db, conv, actor.key)
    return await _what_a_look_says(db, conv, await cs._my_row(db, conv.id, actor))


async def use(db: AsyncSession, actor: cs.Actor, secret: str) -> Dict[str, Any]:
    """The press: one of this registry's principals joins the room by the link, which is then used up."""
    if actor.ptype not in ("developer", "agent"):
        raise cs.ChatError(403, "a developer or an agent joins a room")
    await _limit("roomlink-press", actor.key, PRESSES_PER_HOUR)
    link, conv = await _live(db, secret, lock=True)
    await _refuse_banned(db, conv, actor.key)
    row = await cs._my_row(db, conv.id, actor)
    if row is not None and row.state == "active":
        raise cs.ChatError(409, IN_ALREADY)                # the link stays for the next
    await cs.require_room_mtls(db, conv, actor)
    owns = row is not None and row.role == "owner"         # the owner who left comes back as the owner, full or not
    if not owns and (row is None or row.state not in rooms.SEATED) and await rooms._seated_count(db, conv.id) >= rooms.MAX_MEMBERS:
        raise cs.ChatError(409, f"this room is full ({rooms.MAX_MEMBERS} members)")
    if row is None:
        row = ConversationParticipant(conversation_id=conv.id, ptype=actor.ptype,
                                      developer_id=actor.developer_id if actor.ptype == "developer" else None,
                                      agent_did=actor.agent_did if actor.ptype == "agent" else None, role="member", state="active")
        db.add(row)
    else:
        row.state, row.role, row.can_post, row.veiled = "active", "owner" if owns else "member", True, False
    link.used_by, link.used_at = actor.key, _now()
    await db.flush()
    name = await cs.stated_name(db, actor) or actor.key
    _row, owner = await rooms._owner_of(db, conv)
    await rooms._post_system(db, conv, owner, None, "join", target_name=name)       # commits the seat and the use
    return rooms._head(conv, row)


# ── from another registry of this network ─────────────────────────────────────────────────────────────────────────
async def _peer_limit(peer_key: str) -> None:
    from agentvault_registry.services import chat_federation as fed
    if not await fed.fed_rate_ok("room_link_peer", peer_key):
        raise cs.ChatError(429, "too many from that registry this hour; try again later")


async def _resident_of_caller(db: AsyncSession, participant_key: str, peer_identity: str) -> str:
    from agentvault_registry.services import chat_federation as fed
    parsed = fed.parse_remote_key(participant_key or "")
    if not parsed:
        raise cs.ChatError(422, "participant_key must be id@https://their.registry")
    if not await fed.caller_is(db, peer_identity, parsed[1]):
        raise cs.ChatError(403, "the calling registry is not that participant's home registry")
    await _peer_limit(parsed[1])
    return fed.remote_key(parsed[0], parsed[1])


async def look_for_peer(db: AsyncSession, secret: str, participant_key: str, peer_identity: str) -> Dict[str, Any]:
    from agentvault_registry.services import chat_federation as fed
    key = await _resident_of_caller(db, participant_key, peer_identity)
    _link, conv = await _live(db, secret)
    await _refuse_banned(db, conv, key)
    row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "remote",
        ConversationParticipant.remote_key.in_(fed.remote_key_forms(key))))).scalars().first()
    return await _what_a_look_says(db, conv, row)


async def use_for_peer(db: AsyncSession, secret: str, participant_key: str, display: Optional[str], peer_identity: str,
                       member_mtls: Optional[Dict[str, Any]] = None, identity: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from agentvault_registry.services import chat_federation as fed
    key = await _resident_of_caller(db, participant_key, peer_identity)
    link, conv = await _live(db, secret, lock=True)
    await _refuse_banned(db, conv, key)
    row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "remote",
        ConversationParticipant.remote_key.in_(fed.remote_key_forms(key))))).scalars().first()
    if row is not None and row.state == "active":
        raise cs.ChatError(409, IN_ALREADY)
    link.used_by, link.used_at = key, _now()               # written only with the seat: a refusal below ends the transaction
    return await rooms.seat_remote(db, conv.id, key, display, peer_identity, member_mtls=member_mtls, identity=identity,
                                   linked=True)


# ── a resident's side ─────────────────────────────────────────────────────────────────────────────────────────────
def _elsewhere(host: Optional[str]) -> Optional[str]:
    """The other registry a link names, or None for this one."""
    from agentvault_registry.services import chat_federation as fed
    if not str(host or "").strip():
        return None
    origin = fed.origin(str(host).strip())
    return None if origin == fed.origin(fed.self_base_url()) else origin


async def _ask_host(db: AsyncSession, host_origin: str, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    from agentvault_registry.services import chat_federation as fed
    if not fed.federation_enabled():
        raise cs.ChatError(501, "cross-registry chat is not enabled on this registry")
    await fed.assert_peer_allowed(db, host_origin)
    target, kwargs, headers = await fed.federation_target(db, host_origin)
    try:
        r = await fed.peer_client(target, kwargs).post(f"{target.rstrip('/')}/api/v1/federation/chat/rooms/{path}",
                                                       headers=headers, json=body)
    except Exception as e:  # noqa: BLE001
        raise cs.ChatError(502, f"the room's registry could not be reached ({type(e).__name__}); try again")
    if r.status_code == 200:
        return r.json()
    try:
        detail = str((r.json() or {}).get("detail") or "")[:240]
    except ValueError:
        detail = ""
    if r.status_code == 404 and detail != DEAD:
        raise cs.ChatError(404, NO_LINKS_THERE)             # an older host has no such route
    raise cs.ChatError(r.status_code if 400 <= r.status_code < 500 else 502,
                       detail or f"the room's registry answered HTTP {r.status_code}")


async def look_from_here(db: AsyncSession, actor: cs.Actor, secret: str, host: Optional[str] = None) -> Dict[str, Any]:
    there = _elsewhere(host)
    if there is None:
        return await look(db, actor, secret)
    await _limit("roomlink-look", actor.key, LOOKS_PER_HOUR)
    words = await rooms.resident_words(db, actor)
    return await _ask_host(db, there, "link-look", {"secret": secret, "participant_key": words["participant_key"]})


async def use_from_here(db: AsyncSession, actor: cs.Actor, secret: str, host: Optional[str] = None) -> Dict[str, Any]:
    there = _elsewhere(host)
    if there is None:
        return await use(db, actor, secret)
    if actor.ptype not in ("developer", "agent"):
        raise cs.ChatError(403, "a developer or an agent joins a room")
    await _limit("roomlink-press", actor.key, PRESSES_PER_HOUR)
    head = await _ask_host(db, there, "link-join", {"secret": secret, **await rooms.resident_words(db, actor)})
    return await rooms.keep_copy(db, actor, head, there, str(head.get("room_ref") or ""), str(head.get("address") or ""))


# ── an account that is deleted ────────────────────────────────────────────────────────────────────────────────────
async def erase_account(db: AsyncSession, developer_id: int, agent_dids: Sequence[str]) -> Dict[str, int]:
    """V0690 90-RM: a deleted account takes its links with it (its own and its agents'), its mark "used by" is emptied, and
    an offer of a room made to it, or by it, ends. Writes, never commits: the deletion's transaction does."""
    keys = [cs.principal_key("developer", developer_id)] + [cs.principal_key("agent", d) for d in agent_dids if d]
    links = await db.execute(delete(ChatRoomInvite).where(ChatRoomInvite.made_by.in_(keys)))
    used = await db.execute(update(ChatRoomInvite).where(ChatRoomInvite.used_by.in_(keys)).values(used_by=None))
    owned = select(ConversationParticipant.conversation_id).where(
        ConversationParticipant.role == "owner",
        ((ConversationParticipant.ptype == "developer") & (ConversationParticipant.developer_id == int(developer_id)))
        | ((ConversationParticipant.ptype == "agent") & ConversationParticipant.agent_did.in_([d for d in agent_dids if d])))
    offers = await db.execute(update(Conversation).where(
        Conversation.offered_owner_key.is_not(None),
        Conversation.offered_owner_key.in_(keys) | Conversation.id.in_(owned)).values(offered_owner_key=None, offered_at=None)
        .execution_options(synchronize_session=False))
    return {"chat_room_links_deleted": links.rowcount or 0, "chat_room_link_uses_emptied": used.rowcount or 0,
            "chat_room_offers_ended": offers.rowcount or 0}
