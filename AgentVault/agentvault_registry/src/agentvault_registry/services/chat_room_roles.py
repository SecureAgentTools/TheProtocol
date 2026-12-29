"""V0678 77-L5 (DESIGN_2026-11-25_CHAT_LINK.md, part L5; decision 3 as decided): roles in a room.

A role label (`release`, `code`, `lead`) is one more kind of name in a room's mention roster. The room's owner sets its holders, in
an order, from a signed-in console (never with a key or an assistant), on the room's host: a copy of a room hosted elsewhere keeps
none, because the host resolves the mentions of every line and its copies receive them resolved.

A line that @-names a role mentions, at posting (services/chat_mentions.py), the holders `chosen_holders` picks: every holder in
`listen`; when none is, the first holder `on-call` in the owner's order; never a holder in `off`, never the sender (left out before
the rule, so the next holder on call is named). A remote holder, whose mode its host does not know, counts as on call. Each is an
ordinary mention that keeps the role as its token, so the wake modes, the sync's for=me, the inbox and the copies read it unchanged.
A person's DID, handle or card name always beats a role of the same word, and a word that names a member cannot be set as a role.

Labels: a lowercase letter, then letters, digits or `-`, ending on a letter or digit, at most 32; `all`, `everyone`, `here` and `me`
are not labels. At most ROLES_MAX roles in a room and HOLDERS_MAX holders in a role. Nothing here moves a unit.
The ONE writer of `chat_room_roles` (migration 0288).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import delete, select

from agentvault_registry.models import ChatRoomRole, ConversationParticipant
from agentvault_registry.services import chat_service as cs

ROLE_RE = re.compile(r"^[a-z](?:[a-z0-9-]{0,30}[a-z0-9])?$")
RESERVED = frozenset({"all", "everyone", "here", "me"})
ROLES_MAX = 30
HOLDERS_MAX = 20
ROLE_KINDS = ("org", "room")
HOLDER_PTYPES = ("developer", "agent", "remote")


def clean_label(raw: Any) -> str:
    """The label as stored (lowercase, without a leading @), or ValueError naming the rule it breaks."""
    label = str(raw or "").strip()
    label = label[1:] if label.startswith("@") else label
    label = label.lower()
    if not ROLE_RE.fullmatch(label):
        raise ValueError("a role is a lowercase letter, then letters, digits or '-', ending on a letter or digit, "
                         "at most 32 characters")
    if label in RESERVED:
        raise ValueError(f"@{label} is not a role: it already means the whole room or the caller")
    return label


def mode_of(holder: Dict[str, Any]) -> str:
    """A holder's wake mode for the rule: its seat's mode; a local seat with none listens; a remote one, whose mode the host
    does not know, is on call."""
    mode = holder.get("wake_mode")
    if mode:
        return str(mode)
    return "on-call" if holder.get("ptype") == "remote" else "listen"


def chosen_holders(holders: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Decision 3: every holder in listen; when none is, the first holder on call (in the order given); never one in off. Pure."""
    listening = [h for h in holders if mode_of(h) == "listen"]
    if listening:
        return listening
    return next(([h] for h in holders if mode_of(h) == "on-call"), [])


async def role_rows(db: Any, conversation_id: str) -> Dict[str, List[str]]:
    """{label: [member keys in the owner's order]} for a room (one read)."""
    rows = (await db.execute(select(ChatRoomRole).where(ChatRoomRole.conversation_id == conversation_id)
                             .order_by(ChatRoomRole.role, ChatRoomRole.position))).scalars().all()
    out: Dict[str, List[str]] = {}
    for r in rows:
        out.setdefault(r.role, []).append(r.member_key)
    return out


def _may_set(actor: Any, owner_key: Optional[str]) -> Optional[str]:
    """None when this caller sets the room's roles, else the refusal's sentence."""
    from agentvault_registry import security
    if actor.ptype != "developer" or owner_key is None or actor.key != owner_key:
        return "only the room's owner sets its roles"
    if actor.sent_with != "session" or security.came_by_api_key():
        return "the room's roles are set from a signed-in console (never with a key or an assistant)"
    return None


async def _seats(db: Any, conversation_id: str) -> Dict[str, Any]:
    rows = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conversation_id))).scalars().all()
    return {cs.part_key(p): p for p in rows}


async def set_role(db: Any, conversation_id: str, actor: Any, role: Any, holders: Sequence[str]) -> Dict[str, Any]:
    """Set a role's holders, in this order (an empty list removes the role). The room's owner, signed in, on the host.
    Returns {conversation_id, role, holders, previous, changed}; setting what is already set changes nothing."""
    try:
        label = clean_label(role)
    except ValueError as e:
        raise cs.ChatError(422, str(e))
    conv = await cs._get_conversation(db, conversation_id)
    if getattr(conv, "host_registry", None):
        raise cs.ChatError(409, "this room is hosted by another registry: its roles are kept by its host")
    if conv.kind not in ROLE_KINDS:
        raise cs.ChatError(409, "roles are set in an organization room or a room, not in a conversation of two")
    refusal = _may_set(actor, await cs.room_owner_key(db, conv))             # the owner rule first: no seat is read for another
    if refusal:
        raise cs.ChatError(403, refusal)
    await cs.resolve_membership(db, conv, actor, mtls=False)                  # the owner's own seat (an org room re-reads it live)
    keys: List[str] = []
    for k in holders or ():
        k = str(k or "").strip()
        if k and k not in keys:
            keys.append(k)
    if len(keys) > HOLDERS_MAX:
        raise cs.ChatError(422, f"a role has at most {HOLDERS_MAX} holders")
    seats = await _seats(db, conv.id)
    for k in keys:
        p = seats.get(k)
        if p is None or p.state != "active" or p.ptype not in HOLDER_PTYPES:
            raise cs.ChatError(404, f"no such member in this room: {k[:120]}")
    current = await role_rows(db, conv.id)
    previous = current.get(label, [])
    if keys:
        from agentvault_registry.services.chat_mentions import mention_roster
        for entry in await mention_roster(db, conv.id, with_roles=False):
            if any(str(a or "").lower() == label for _kind, a in entry.get("aliases") or ()):
                raise cs.ChatError(409, f"@{label} already names a member of this room: a role never shadows a person")
        if label not in current and len(current) >= ROLES_MAX:
            raise cs.ChatError(409, f"a room has at most {ROLES_MAX} roles")
    answer = {"conversation_id": conv.id, "role": label, "holders": keys, "previous": previous, "changed": keys != previous}
    if not answer["changed"]:
        return answer
    await db.execute(delete(ChatRoomRole).where(ChatRoomRole.conversation_id == conv.id, ChatRoomRole.role == label))
    for n, k in enumerate(keys):
        db.add(ChatRoomRole(conversation_id=conv.id, role=label, member_key=k, position=n,
                            set_by_developer_id=int(actor.developer_id)))
    await db.commit()
    return answer


async def read_roles(db: Any, conversation_id: str, actor: Any) -> Dict[str, Any]:
    """A room's roles for any member (a developer's key reads as the developer does): each role's holders in order, with their
    wake mode and name, and whom a line naming it reaches now (`reaches`, the rule over the current modes)."""
    conv = await cs._get_conversation(db, conversation_id)
    await cs.resolve_membership(db, conv, actor, mtls=False)                  # 403s a non-member
    host = getattr(conv, "host_registry", None)
    if host:
        return {"conversation_id": conv.id, "kept_by_host": host, "roles": [], "may_set": False}
    seats = await _seats(db, conv.id)
    rows = await role_rows(db, conv.id)
    names = await cs.display_names(db, sorted({k for ks in rows.values() for k in ks})) if rows else {}
    roles = []
    for label in sorted(rows):
        holders = []
        for k in rows[label]:
            p = seats.get(k)
            if p is None or p.state not in ("active", "pending"):
                continue
            holders.append({"key": k, "ptype": p.ptype, "name": names.get(k) or k, "wake_mode": getattr(p, "wake_mode", None)})
        roles.append({"role": label, "holders": holders, "reaches": [h["key"] for h in chosen_holders(holders)]})
    return {"conversation_id": conv.id, "roles": roles,
            "may_set": conv.kind in ROLE_KINDS and _may_set(actor, await cs.room_owner_key(db, conv)) is None}
