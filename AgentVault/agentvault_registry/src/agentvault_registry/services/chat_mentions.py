"""V0650 (h) (2026-10-31): server-side @mentions in chat.

Order gwo_2c71fdfcbc1b74d55549ed8d. A message's `@name` tokens resolve to principals of its conversation and are stored
with it (chat_messages.mentions, migration 0201), so a reader can ask for the messages that name it
(GET .../messages?mentions=me) instead of every client scanning every body for its own name.

What a name is, in one place:
  * a participant developer's HANDLE (unique on this registry; the address `@name` already is in the chat routes);
  * a participant agent's CARD NAME, only where exactly one participant carries it (card names are not unique);
  * a participant agent's DID, exactly (the DID is the address, so `@did:...` always resolves).
A handle beats an equal card name. The `@` starts the body or follows a character that is not a letter, digit, `_` or
`@` (an e-mail address is never a mention); the name may not run on into a letter, digit, `_`, `-` or `:` plus a word
character (`@scout` is not `@scouting`; `@Scout:` and `@Scout.` are `@Scout`). Case is ignored and, at one `@`, the
longest name wins. An unknown or ambiguous name, a non-participant, a developer without a handle (display names and
e-mails are never matched) and the sender itself resolve to nothing: a mention is never an error.

The roster is the thread's developer and agent rows in state active or pending (the rows an org room seeds so its
agents are addressable), and (Batch B P2) its remote rows: a member on another registry by its DID (unique, as a local
agent's), and by the handle in its address and the name its home states, both ranked as a card name is (they never shadow
a local handle, and only a unique one resolves).

V0678 77-L5: a ROLE of the room (services/chat_room_roles.py) is one more kind of name, ranked last: a person's DID, handle or
card name of the same word always wins (an ambiguous card name too: it names nobody, and the role does not step in). A role
names, as ordinary mentions that keep the role as their token (and `role`), the holders chosen_holders picks after leaving the
sender out: every holder in listen, else the first on call.
"""
from __future__ import annotations

import logging
import re
import types
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, select, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.models import ChatMessage, ConversationParticipant
from agentvault_registry.services import chat_service as cs

logger = logging.getLogger(__name__)

MENTIONS_MAX = 50          # entries stored per message
ALIAS_MAX = 120            # a longer card name is not something people type after "@"
MENTION_KINDS = ("text", "card")
_RANK = ("did", "handle")  # unique addresses, in the order they win; a card name comes last and must be unique


def _choose(cands: Sequence[Tuple[str, dict]]) -> Optional[dict]:
    """The one principal an alias names, or None. A DID or a handle names one principal by construction; a card name
    only where a single participant carries it."""
    for kind in _RANK:
        hits = {p["key"]: p for k, p in cands if k == kind}
        if hits:
            return next(iter(hits.values())) if len(hits) == 1 else None
    hits = {p["key"]: p for k, p in cands if k == "name"}
    if hits:
        return next(iter(hits.values())) if len(hits) == 1 else None
    roles = {p["key"]: p for k, p in cands if k == "role"}        # V0678 77-L5: a role last, one per word in a room
    return next(iter(roles.values())) if len(roles) == 1 else None


def resolve_mentions(body: Optional[str], roster: Sequence[dict], sender_key: Optional[str]) -> List[dict]:
    """The principals a body @mentions, in order of first appearance, at most MENTIONS_MAX, never the sender.

    `roster` entries: {key, ptype, developer_id, agent_did, aliases: [(kind, alias), ...]} with kind did|handle|name.
    Each result: {key, ptype, developer_id, agent_did, token} (token: the name as written); a role's holders carry `role` too.
    A role entry (ptype "role") holds its holders' roster entries in the owner's order, each with its seat's wake_mode."""
    if not body or "@" not in body or not roster:
        return []
    by_alias: Dict[str, List[Tuple[str, dict]]] = {}
    for p in roster:
        for kind, alias in p.get("aliases") or ():
            a = str(alias or "").strip()
            if a and len(a) <= ALIAS_MAX:
                by_alias.setdefault(a.lower(), []).append((kind, p))
    if not by_alias:
        return []
    names = sorted(by_alias, key=len, reverse=True)          # the longest name wins at one "@"
    pattern = re.compile(r"(?<![\w@])@(" + "|".join(re.escape(n) for n in names) + r")(?![\w-]|:\w)",
                         re.IGNORECASE)
    out: List[dict] = []
    seen = set()
    for m in pattern.finditer(body):
        token = m.group(1)
        p = _choose(by_alias.get(token.lower(), ()))
        if p is not None and p.get("ptype") == "role":
            from agentvault_registry.services.chat_room_roles import chosen_holders
            for h in chosen_holders([h for h in p.get("holders") or () if h["key"] != sender_key]):
                if h["key"] in seen or len(out) >= MENTIONS_MAX:
                    continue
                seen.add(h["key"])
                out.append({"key": h["key"], "ptype": h["ptype"], "developer_id": h.get("developer_id"),
                            "agent_did": h.get("agent_did"), "token": token, "role": p["role"]})
            if len(out) >= MENTIONS_MAX:
                break
            continue
        if p is None or p["key"] == sender_key or p["key"] in seen:
            continue
        seen.add(p["key"])
        out.append({"key": p["key"], "ptype": p["ptype"], "developer_id": p.get("developer_id"),
                    "agent_did": p.get("agent_did"), "token": token})
        if len(out) >= MENTIONS_MAX:
            break
    return out


async def mention_roster(db: AsyncSession, conversation_id: str, *, with_roles: bool = True) -> List[dict]:
    """The thread's addressable principals with their aliases (one participants read, then at most one read of the
    developers' handles and one of the agents' card names); V0678 77-L5: each with its seat's wake_mode, and (with_roles)
    the room's roles after them (one read of chat_room_roles), each holding its holders still in the roster."""
    parts = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conversation_id,
        ConversationParticipant.state.in_(("active", "pending")),
        ConversationParticipant.ptype.in_(("developer", "agent", "remote"))))).scalars().all()
    dev_ids = sorted({int(p.developer_id) for p in parts if p.ptype == "developer" and p.developer_id is not None})
    dids = sorted({str(p.agent_did).lower() for p in parts if p.ptype == "agent" and p.agent_did})
    handles: Dict[int, str] = {}
    if dev_ids:
        # resolve_handle's predicate: a deleted or suspended account's handle addresses nobody
        rows = (await db.execute(sa_text(
            "SELECT id, handle FROM developers WHERE id IN :ids AND handle IS NOT NULL "
            "AND deleted_at IS NULL AND is_suspended = false AND COALESCE(deletion_status, '') <> 'anonymized'"
        ).bindparams(bindparam("ids", expanding=True)), {"ids": dev_ids})).all()
        handles = {int(r[0]): str(r[1]) for r in rows if r[1]}
    card_names: Dict[str, set] = {}
    if dids:
        # agent names live on agent_cards (the agents table has no name column)
        rows = (await db.execute(sa_text(
            "SELECT agent_did, name FROM agent_cards WHERE lower(agent_did) IN :d"
        ).bindparams(bindparam("d", expanding=True)), {"d": dids})).all()
        for r in rows:
            if r[0] and r[1]:
                card_names.setdefault(str(r[0]).lower(), set()).add(str(r[1]))
    roster: Dict[str, dict] = {}
    for p in parts:
        key = cs.part_key(p)
        if p.ptype == "developer" and p.developer_id is not None:
            h = handles.get(int(p.developer_id))
            roster[key] = {"key": key, "ptype": "developer", "developer_id": int(p.developer_id), "agent_did": None,
                           "aliases": [("handle", h)] if h else []}
        elif p.ptype == "agent" and p.agent_did:
            did = str(p.agent_did)
            roster[key] = {"key": key, "ptype": "agent", "developer_id": None, "agent_did": did,
                           "aliases": [("did", did)] + [("name", n) for n in sorted(card_names.get(did.lower(), ()))]}
        elif p.ptype == "remote" and p.remote_key:
            from agentvault_registry.services import chat_federation as _fed
            parsed = _fed.parse_remote_key(p.remote_key)
            if not parsed:
                continue
            ident = str(parsed[0])
            aliases: List[Tuple[str, str]] = []
            if ident.lower().startswith("did:"):
                aliases.append(("did", ident))
            elif not ident.lower().startswith("dev:"):
                aliases.append(("name", ident))            # its handle on its home
            if getattr(p, "display_name", None):
                aliases.append(("name", str(p.display_name)))
            roster[key] = {"key": key, "ptype": "remote", "developer_id": None,
                           "agent_did": ident if ident.lower().startswith("did:") else None, "aliases": aliases}
    for p in parts:                                   # V0678 77-L5: the seat's wake mode, which a role's rule reads
        entry = roster.get(cs.part_key(p))
        if entry is not None:
            entry["wake_mode"] = getattr(p, "wake_mode", None)
    out = list(roster.values())
    if with_roles:
        from agentvault_registry.services.chat_room_roles import role_rows
        for label, keys in (await role_rows(db, conversation_id)).items():
            holders = [roster[k] for k in keys if k in roster]
            if holders:
                out.append({"key": f"role:{label}", "ptype": "role", "role": label, "developer_id": None, "agent_did": None,
                            "aliases": [("role", label)], "holders": holders})
    return out


def named_text(kind: str, body: Optional[str], card: Optional[dict]) -> str:
    """The words of a line that can name somebody: its body, and for a card its title (V0689 89-CL)."""
    data = card.get("data") if kind == "card" and isinstance(card, dict) else None
    title = data.get("title") if isinstance(data, dict) else None
    return "\n".join(t for t in (body, title) if isinstance(t, str) and t)


async def mentions_for(db: AsyncSession, conversation_id: str, sender: Any, kind: str, body: Optional[str],
                       rail_author: bool, card: Optional[dict] = None) -> Optional[List[dict]]:
    """What insert_message stores: the resolved mentions of a person's or an agent's text or card (body and title), or None.
    A rail-authored row, a system row and words without "@" cost nothing (no read at all)."""
    if rail_author or kind not in MENTION_KINDS:
        return None
    text = named_text(kind, body, card)
    if "@" not in text:
        return None
    found = resolve_mentions(text, await mention_roster(db, conversation_id), getattr(sender, "key", None))
    return found or None


async def with_reply(db: AsyncSession, conv: Any, sender: Any, kind: str, reply_to: Optional[str],
                     found: Optional[List[dict]]) -> Optional[List[dict]]:
    """V0689 89-CL: a reply reaches the author of the line it answers, as if it had named them. `found` plus that author,
    marked `reply`, with no token (no word of the line names them). Nobody is added in a direct conversation (every line
    there reaches the other side), for a rail's line, for one's own line, for an author who is no longer in the room, and
    for an agent's answer to a line that is itself an answer, so that two agents cannot wake each other without end."""
    if not reply_to or kind not in MENTION_KINDS or conv.kind in cs.PAIR_KINDS:
        return found
    line = (await db.execute(select(ChatMessage.sender_ptype, ChatMessage.sender_id, ChatMessage.reply_to).where(
        ChatMessage.conversation_id == conv.id, ChatMessage.id == reply_to))).first()
    if line is None or line[0] not in ("developer", "agent", "remote") or (sender.ptype == "agent" and line[2]):
        return found
    key = cs.principal_key(line[0], line[1])
    if key == sender.key or len(found or ()) >= MENTIONS_MAX or any(m.get("key") == key for m in found or ()):
        return found
    author = next((p for p in await mention_roster(db, conv.id, with_roles=False) if p["key"] == key), None)
    if author is None:
        return found
    return list(found or ()) + [{"key": key, "ptype": author["ptype"], "developer_id": author.get("developer_id"),
                                 "agent_did": author.get("agent_did"), "token": "", "reply": True}]


async def newly_named(db: AsyncSession, conv: Any, msg: Any, body: str, editor_key: str) -> List[dict]:
    """V0689 89-CL: the members an edit names whom the line did not name before. The line keeps them beside its earlier
    names (the caller commits that with the edit), so each is called once, however often the line is changed. A direct
    conversation adds nobody: the other side has the line already."""
    if conv.kind in cs.PAIR_KINDS or "@" not in body:
        return []
    had = cs._mentions_list(msg.mentions)
    have = {m.get("key") for m in had}
    found = resolve_mentions(body, await mention_roster(db, conv.id), editor_key)
    new = [m for m in found if m["key"] not in have][:max(0, MENTIONS_MAX - len(had))]
    if new:
        msg.mentions = had + new
    return new


async def say_named(db: AsyncSession, conv: Any, msg: Any, new: List[dict], editor_key: str, editor_name: str, rev: int) -> None:
    """The room's own line that calls the newly named, as a line that names them does: it wakes them, pushes and stands in
    "For me". A waiting reader reads new lines only, so the edit alone would call nobody. Its copies on other registries get
    it as every line of the room. Never raises: the edit stands whether or not the call went."""
    try:
        rail = cs.Actor("system", display_name="Room", system_id="room-named")
        card = {"by": editor_key, "by_name": editor_name, "action": "named",
                "target_name": ", ".join(str(m.get("token") or "") for m in new), "message_id": str(msg.id),
                "message_seq": int(msg.seq),      # a copy knows the edited line by the host's number, not by its id
                "at": cs._as_utc(msg.created_at).isoformat() if msg.created_at else None}

        async def _to_copies(line) -> None:
            if conv.kind == "room" and not getattr(conv, "host_registry", None):
                from agentvault_registry.services import chat_federation as fed
                await fed.enqueue_delivery(db, conv, line, rail.display_name)
        line, duplicate = await cs.insert_message(
            db, conv, None, rail, "system", "room.named", card, client_ref=f"named-{msg.id}-{rev}", rail_author=True,
            mark_read=False, before_commit=_to_copies, rail_mentions=new)
        if duplicate:
            return
        out = cs.serialize_message(line)
        out["sender_name"] = editor_name
        recipients = await cs.recipients_snapshot(db, conv, types.SimpleNamespace(key=editor_key))
        if recipients:
            cs.deliver(conv.id, conv.kind, out, recipients, editor_name)
    except Exception as e:  # noqa: BLE001: a call beside an edit that is already stored
        logger.warning("[CHAT] the line that calls the newly named of message %s was not posted: %s: %s",
                       msg.id, type(e).__name__, e)


async def call_named(conversation_id: str, message_id: str, new: List[dict], editor_key: str, editor_name: str, rev: int) -> None:
    """say_named() in a database session of its own, to be spawned: the edit is stored and answered, and a line that cannot be
    stored must not take the request's session with it."""
    from agentvault_registry.database import get_db_context
    from agentvault_registry.models import Conversation
    try:
        async with get_db_context() as db:
            conv = await db.get(Conversation, conversation_id)
            msg = await db.get(ChatMessage, message_id)
            if conv is not None and msg is not None:
                await say_named(db, conv, msg, new, editor_key, editor_name, rev)
    except Exception as e:  # noqa: BLE001: a call beside an edit that is already stored
        logger.warning("[CHAT] the line that calls the newly named of message %s was not posted: %s: %s",
                       message_id, type(e).__name__, e)
