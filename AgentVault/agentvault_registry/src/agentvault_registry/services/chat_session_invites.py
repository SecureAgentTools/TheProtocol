"""V0677 77-SI (order gwo_d29abaeaa6f42c89cf63ff57; sessionlogs2026/DESIGN_2026-11-25_CHAT_LINK.md, part 4 "Add a session" and the
runner's `init --invite`, under the design's rules 2 and 4): a single-use session invite.

    POST /api/v1/chat/session-invites          {agent_did, role, rooms} -> {invite, expires_at}   the agent's owner, signed in
    POST /api/v1/chat/session-invites/redeem   {invite}                 -> the seats it made       the agent, with its own token

The console's "Add a session" (77-LA) asks for one at the end of its pass and shows `tp-chat init --invite <invite>`; the runner
(77-LR1, 77-LR2) redeems it with the agent's own credential. An invite carries the owner's choice (this agent, these rooms, this role) and
no authority of its own:

  - It seats the agent only where the room's own rule seats it. The rule is cs.resolve_membership, the one every chat route asks before a
    principal reads or posts: the agent's organization's room, a guest seat it holds, a room it has joined. It is asked in its check mode
    (nothing written) when the invite is issued and again when it is redeemed, and the redeem's seat is that function's own act (a
    member's first touch makes its seat). An invite never makes a guest seat or a room's invitation: those are their operators' acts.
    "Rooms where the owner may seat the agent" is read as the AGENT's standing in each room, not the issuer's: the chat service has no
    rule by which one developer seats another principal, and the owner already seats the agent wherever that rule does, by acting as it
    (its own token, or the owner's session token). So the invite adds no reach the agent's own token lacks; an organization that removes
    a member and keeps the member's agent assigned (routers/organizations.py) keeps that agent in its room, invite or not.
  - It carries no credential: a random value, shown once in the answer to its issue and stored only as its sha256 (no route reads it).
  - It is used once (redeemed_at, set by one UPDATE that requires it unset), before it expires (TTL_S: the design names no expiry, so 15
    minutes), by the agent it names, with that agent's own token. A developer's token, a key or the owner's session token never redeems it.
  - It is void once its owner's authority behind it ends: the agent changed owners, the account is suspended or deleted, or the session it
    was issued from ended (a logout everywhere or a password change moves the developer's token version).
  - Nothing it seats decides an approval: the decide route takes a signed-in developer and refuses every agent token and every key
    (routers/chat.py decide_approvals).

The role's wake mode goes on the seats the redeem MAKES, and only there. A seat the agent already held keeps its mode, whatever it is,
and the answer says so: the console's pass sets the mode its owner chose on every seat the agent holds (PUT .../wake, the room's owner,
signed in) before it asks for the invite, and setting the mode a seat already has writes no line, so the room cannot tell a chosen mode
from an untouched one, and a redeem must not overwrite a choice. The role's wake rules
(gather_seconds, budget_per_hour, quiet_hours) wait for 77-L2's setter: today's setter takes the mode alone, and the answer names the
rules still waiting.

CHAT_SESSION_INVITES_ENABLED: off unless set. Off, both routes answer 403 before the body is read and are left out of the OpenAPI schema
(routers/chat_session_invites.py); the public registry-config states it (main.py). Nothing here moves a unit.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import secrets
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func, select, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.services import chat_service as cs

logger = logging.getLogger(__name__)

SWITCH = "CHAT_SESSION_INVITES_ENABLED"
TTL_S = 15 * 60                     # the design names no expiry for the invite
PREFIX = "inv_"
#: PREFIX and secrets.token_urlsafe(32): inside the console's runnerCommand rule (^[A-Za-z0-9._~-]{8,200}$), one word for a shell
INVITE_RE = re.compile(r"^inv_[A-Za-z0-9_-]{43}$")
MAX_ROOMS = 20
ROOM_ID_MAX = 64
MAX_OPEN_PER_ISSUER = 20            # invites one developer holds unused and unexpired at once
ROOM_KINDS = ("org", "room")        # an organization's room, a cross-frame room (hosted here, or this registry's copy of one)
RULE_FIELDS = ("gather_seconds", "budget_per_hour", "quiet_hours")
RULES_WAIT_FOR = "77-L2, the seat's wake rules: today's wake setter takes the mode alone"
#: the five role templates of "Add a session": the wake mode of each, and the rules 77-L2 will set (the console's
#: services/chat/addSession.ts ROLE_TEMPLATES holds the same values; the two must agree)
ROLES: Dict[str, Dict[str, Any]] = {
    "lead": {"wake_mode": "listen", "gather_seconds": 30, "budget_per_hour": 30, "quiet_hours": None},
    "code": {"wake_mode": "on-call", "gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": None},
    "test": {"wake_mode": "on-call", "gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": None},
    "release": {"wake_mode": "on-call", "gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": None},
    "watch": {"wake_mode": "listen", "gather_seconds": 120, "budget_per_hour": 6, "quiet_hours": None},
}
NOT_YOURS = "no agent of yours on this registry has this DID: an invite is issued by the agent's owner, signed in"
KEPT = ("the agent held this seat before the invite: its wake mode is kept (its owner sets it in the console's pass, or the agent "
        "with PUT .../wake)")
_TRUE = ("1", "true", "yes", "on")


class InviteRefusal(Exception):
    """A refusal by name: the HTTP status, a code word and one sentence a person can act on (the router answers `code: sentence`)."""

    def __init__(self, status_code: int, code: str, sentence: str):
        super().__init__(f"{code}: {sentence}")
        self.status_code, self.code, self.sentence = status_code, code, sentence

    @property
    def detail(self) -> str:
        return f"{self.code}: {self.sentence}"


def enabled() -> bool:
    """CHAT_SESSION_INVITES_ENABLED: off unless set to a yes word (1, true, yes, on)."""
    return (os.environ.get(SWITCH) or "").strip().lower() in _TRUE


def new_invite() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def invite_hash(invite: str) -> str:
    """The one form an invite is kept in: the sha256 of the value, in hex."""
    return hashlib.sha256(str(invite or "").encode()).hexdigest()


def role_rules(role: str) -> Dict[str, Any]:
    """The wake rules of a role, the ones 77-L2's setter will take (none of them is set today)."""
    return {k: ROLES[role][k] for k in RULE_FIELDS}


def _iso(t: Any) -> Optional[str]:
    return t.isoformat() if t is not None else None


def _clean_rooms(rooms: Any) -> List[str]:
    if not isinstance(rooms, (list, tuple)):
        raise InviteRefusal(422, "rooms", f"rooms names 1 to {MAX_ROOMS} room ids")
    out: List[str] = []
    for r in rooms:
        rid = str(r or "").strip() if isinstance(r, str) else ""
        if not rid or len(rid) > ROOM_ID_MAX:
            raise InviteRefusal(422, "rooms", f"each room is a conversation id of 1 to {ROOM_ID_MAX} characters")
        if rid not in out:
            out.append(rid)
    if not out or len(out) > MAX_ROOMS:
        raise InviteRefusal(422, "rooms", f"rooms names 1 to {MAX_ROOMS} room ids")
    return out


async def _agent(db: AsyncSession, did: str) -> Optional[models.Agent]:
    return (await db.execute(select(models.Agent).where(
        func.lower(models.Agent.did) == str(did or "").strip().lower()))).scalars().first()


async def seat_check(db: AsyncSession, conversation_id: str, agent: cs.Actor) -> Tuple[Any, Any]:
    """The seat `agent` may hold in this room by the room's own rule, nothing written: (the conversation, its seat or the seat the act
    would make). The rule is cs.resolve_membership in its check mode; a refusal names the room and quotes the room's own sentence (said
    to the agent). Only a room (an organization's or a cross-frame one), not archived, and only an active seat."""
    from agentvault_registry.models import Conversation
    conv = (await db.execute(select(Conversation).where(Conversation.id == conversation_id))).scalars().first()
    if conv is None:
        raise InviteRefusal(404, "no_such_room", f"room {conversation_id}: no such room on this registry")
    if conv.kind not in ROOM_KINDS:
        raise InviteRefusal(409, "not_a_room", f"room {conversation_id}: a session invite seats an agent in a room (an organization's "
                                               f"room or a cross-frame room), and this is a {conv.kind} conversation")
    if getattr(conv, "archived_at", None) is not None:
        raise InviteRefusal(409, "room_archived", f"room {conversation_id}: {cs.ARCHIVED_POST}")
    try:
        seat = await cs.resolve_membership(db, conv, agent, seat=False)
    except cs.ChatError as e:
        raise InviteRefusal(e.status_code if e.status_code >= 500 else 403, "cannot_seat",
                            f"room {conversation_id}: the room's rule gives the agent no seat here (the room says to the agent: "
                            f"{e.detail})")
    state = getattr(seat, "state", None) or "active"
    if state != "active":
        raise InviteRefusal(409, "seat_not_active", f"room {conversation_id}: the agent's seat here is {state}, and an invite seats an "
                                                    "agent only where its seat is active or the room's rule makes one")
    return conv, seat


async def _open_invites(db: AsyncSession, developer_id: int) -> int:
    return int((await db.execute(sa_text(
        "SELECT count(*) FROM chat_session_invites WHERE issuer_developer_id = :d AND redeemed_at IS NULL AND expires_at > now()"),
        {"d": int(developer_id)})).scalar() or 0)


async def issue(db: AsyncSession, developer: Any, *, agent_did: str, role: str, rooms: Sequence[str]) -> Dict[str, str]:
    """Issue one invite for one of `developer`'s agents, for rooms whose own rule seats it (the agent's standing in each room, which the
    owner already reaches by acting as the agent: the module's docstring). COMMITS. Answers {invite, expires_at}: the invite is shown
    here once and never again (only its sha256 is kept)."""
    from agentvault_registry.services.chat_approvals import db_now
    if role not in ROLES:
        raise InviteRefusal(422, "unknown_role", f"role is one of {', '.join(ROLES)}")
    wanted = _clean_rooms(rooms)
    agent = await _agent(db, agent_did)
    if agent is None or int(agent.creator_developer_id) != int(developer.id):
        # one answer for a DID with no agent and for another owner's agent: the refusal never tells whose agent a DID is
        raise InviteRefusal(403, "not_your_agent", NOT_YOURS)
    if (agent.status or "active") != "active":
        raise InviteRefusal(409, "agent_not_active", f"the agent is {agent.status}: an invite seats an active agent only")
    actor = cs.Actor("agent", agent_did=agent.did)
    for rid in wanted:
        await seat_check(db, rid, actor)
    if await _open_invites(db, developer.id) >= MAX_OPEN_PER_ISSUER:
        raise InviteRefusal(429, "too_many_open", f"you hold {MAX_OPEN_PER_ISSUER} unused invites: one is used or expires (in at most "
                                                  f"{TTL_S // 60} minutes) before another is issued")
    now = await db_now(db)
    invite = new_invite()
    row = models.ChatSessionInvite(
        id=str(uuid.uuid4()), token_sha256=invite_hash(invite), agent_did=agent.did, issuer_developer_id=int(developer.id),
        issuer_token_version=int(getattr(developer, "token_version", 0) or 0), role=role, rooms=wanted, created_at=now,
        expires_at=now + datetime.timedelta(seconds=TTL_S))
    db.add(row)
    await db.commit()                       # the invite exists before its audit line (the audit writer commits on its own)
    row_id, expires_at, issuer_id, did = row.id, _iso(row.expires_at), str(developer.id), agent.did
    await _audit(db, [("session_invite_issued", "developer", issuer_id, "chat_session_invite", row_id,
                       {"agent_did": did, "role": role, "rooms": len(wanted), "expires_at": expires_at})])
    return {"invite": invite, "expires_at": expires_at}


async def _by_invite(db: AsyncSession, invite: str) -> Optional[Any]:
    if not INVITE_RE.match(str(invite or "")):
        return None
    return (await db.execute(sa_text(
        "SELECT id, agent_did, issuer_developer_id, issuer_token_version, role, rooms, expires_at, redeemed_at "
        "FROM chat_session_invites WHERE token_sha256 = :h"), {"h": invite_hash(invite)})).first()


async def _issuer_refusal(db: AsyncSession, inv: Any) -> Optional[InviteRefusal]:
    """The authority behind the invite, read now: the agent still its issuer's, the issuer's account able to act, the session it was
    issued from not ended."""
    agent = await _agent(db, inv.agent_did)
    if agent is None or int(agent.creator_developer_id) != int(inv.issuer_developer_id):
        return InviteRefusal(409, "owner_changed", "the agent no longer belongs to the developer who issued this invite: its owner issues "
                                                   "a new one")
    if (agent.status or "active") != "active":
        return InviteRefusal(409, "agent_not_active", f"the agent is {agent.status}")
    dev = (await db.execute(select(
        models.Developer.token_version, models.Developer.is_suspended, models.Developer.deleted_at, models.Developer.deletion_status
    ).where(models.Developer.id == int(inv.issuer_developer_id)))).first()
    if dev is None or dev[1] or dev[2] is not None or dev[3] == "anonymized":
        return InviteRefusal(409, "issuer_inactive", "the account that issued this invite can no longer act")
    if int(dev[0] or 0) != int(inv.issuer_token_version or 0):
        return InviteRefusal(409, "issuer_session_ended", "the session this invite was issued from ended (a logout everywhere or a "
                                                          "password change): its owner signs in and issues a new one")
    return None


async def _claim(db: AsyncSession, invite_id: str) -> Optional[Any]:
    """The invite's one use: set only while unset and before its expiry. The one place that decides both."""
    got = (await db.execute(sa_text(
        "UPDATE chat_session_invites SET redeemed_at = now() "
        "WHERE id = :id AND redeemed_at IS NULL AND expires_at > now() RETURNING redeemed_at"), {"id": invite_id})).first()
    return got[0] if got else None


async def _why_not_claimed(db: AsyncSession, invite_id: str) -> InviteRefusal:
    row = (await db.execute(sa_text("SELECT expires_at, redeemed_at FROM chat_session_invites WHERE id = :id"),
                            {"id": invite_id})).first()
    if row is not None and row[1] is not None:
        return InviteRefusal(409, "already_used", f"this invite was used at {_iso(row[1])}: an invite seats once, and its owner issues a "
                                                  "new one")
    return InviteRefusal(410, "expired", f"this invite expired at {_iso(row[0]) if row else 'its time'}: its owner issues a new one")


async def _release(db: AsyncSession, invite_id: str, claimed_at: Any) -> None:
    """Give a claim back when no room seated the agent after all (a room's rule changed since the invite was issued)."""
    await db.execute(sa_text("UPDATE chat_session_invites SET redeemed_at = NULL WHERE id = :id AND redeemed_at = :t"),
                     {"id": invite_id, "t": claimed_at})
    await db.commit()


async def _audit(db: AsyncSession, rows: List[Tuple[str, str, str, str, str, Dict[str, Any]]]) -> None:
    """The security audit rows, written LAST: the writer commits, or on its own failure rolls the session back, which expires every object
    the session holds, so nothing after it may read one. Best effort, as on the chat routes; never the invite, only its row id."""
    from agentvault_registry.services.admin_audit import log_chat_action
    for action, actor_type, actor_id, target_type, target_id, details in rows:
        try:
            await log_chat_action(db, action=action, actor_type=actor_type, actor_id=actor_id, target_type=target_type,
                                  target_id=target_id[:255], details=details)
        except Exception:  # noqa: BLE001 - what it records is committed; the audit row is best effort
            logger.warning("%s audit write failed (session invite)", action, exc_info=True)


async def _deliver_wake_line(db: AsyncSession, conv: Any, actor: cs.Actor, answer: Dict[str, Any]) -> None:
    """The wake line's live delivery, as PUT .../wake delivers it after the same setter (routers/chat.py put_wake_mode). The line is
    committed with the mode before this runs; a delivery that fails leaves it for the members' next read of the room."""
    try:
        payload = dict(answer["system_message"])
        payload["sender_name"] = actor.display_name
        recipients = await cs.recipients_snapshot(db, conv, actor)
        cs.deliver(conv.id, conv.kind, payload, recipients, actor.display_name)
    except cs.ChatError:
        logger.warning("session invite: the wake line of %s was committed and not delivered live", conv.id, exc_info=True)


async def _seat_and_wake(db: AsyncSession, conversation_id: str, agent: cs.Actor, mode: str) -> Tuple[Dict[str, Any], Optional[tuple]]:
    """The act in one room: the seat (cs.resolve_membership, a member's first touch), then, on a seat this act MADE, the role's wake mode
    (cs.set_wake_mode, the agent setting its own, its line delivered as the route delivers it); a seat the agent held keeps its mode. A
    refusal here (the room changed, or went, since the redeem's check) is reported for this room alone: the invite is claimed by now,
    so no ChatError may leave this function as a 500. Read by its id: a rollback in an earlier room expired every object the session
    held. Answers (this room's result, the audit row of its wake line or None)."""
    out: Dict[str, Any] = {"conversation_id": conversation_id}
    try:
        conv = await cs._get_conversation(db, conversation_id)
        out.update({"conversation_id": conv.id, "address": cs.room_join_address(conv), "kind": conv.kind,
                    "hosted_here": not getattr(conv, "host_registry", None)})
        had_seat = await cs._my_row(db, conversation_id, agent) is not None
        seat = await cs.resolve_membership(db, conv, agent)
        await db.commit()
    except cs.ChatError as e:
        await db.rollback()
        return {**out, "seat": "refused", "refused": e.detail}, None
    state = getattr(seat, "state", None) or "active"
    if state != "active":
        return {**out, "seat": state, "refused": f"the agent's seat here is {state}"}, None
    out["seat"] = "held" if had_seat else "made"
    current = getattr(seat, "wake_mode", None) or "listen"
    if had_seat:
        return {**out, "wake_mode": current, "wake_mode_set": False, "wake_mode_kept": KEPT}, None
    try:
        answer, msg, conv = await cs.set_wake_mode(db, conversation_id, agent, mode)
    except cs.ChatError as e:
        await db.rollback()
        return {**out, "wake_mode": current, "wake_mode_set": False, "wake_refused": e.detail}, None
    line = None
    if msg is not None:
        await _deliver_wake_line(db, conv, agent, answer)
        line = ("chat.wake_mode", agent.ptype, str(agent.sender_id), "chat_participant", str(answer["member"]),
                {"conversation_id": conversation_id, "from": answer["previous"], "to": mode, "via": "session_invite"})
    return {**out, "wake_mode": answer["wake_mode"], "wake_mode_was": answer["previous"], "wake_mode_set": bool(answer["changed"])}, line


async def redeem(db: AsyncSession, agent: cs.Actor, invite: str) -> Dict[str, Any]:
    """The agent named by the invite takes its seats, with its own token. COMMITS. The order: the invite is known, it names this agent,
    its owner's authority still stands, then the one claim (unused, unexpired), then every room asked again (a room that no longer seats
    the agent refuses the whole invite and gives the claim back), then the seats (a room that changed or went between that check and its
    act is refused in its own entry, never a 500 over a spent invite). Answers what was seated; never a credential."""
    inv = await _by_invite(db, invite)
    if inv is None:
        raise InviteRefusal(404, "no_such_invite", "this registry gave out no such invite")
    if str(inv.agent_did or "").lower() != str(agent.agent_did or "").lower():
        raise InviteRefusal(403, "not_this_agent", "this invite seats another agent: it is redeemed with the token of the agent it names")
    why = await _issuer_refusal(db, inv)
    if why is not None:
        raise why
    claimed_at = await _claim(db, inv.id)
    if claimed_at is None:
        await db.rollback()
        raise await _why_not_claimed(db, inv.id)
    await db.commit()
    stored = inv.rooms if isinstance(inv.rooms, list) else json.loads(inv.rooms or "[]")
    rooms = [str(r) for r in stored]
    try:
        for rid in rooms:
            await seat_check(db, rid, agent)          # every room asked again, nothing written
    except InviteRefusal:
        await db.rollback()
        await _release(db, inv.id, claimed_at)
        raise
    mode = ROLES[inv.role]["wake_mode"]
    seated, lines = [], []
    for rid in rooms:                             # by id: a rollback in one room expires every object the session holds
        result, line = await _seat_and_wake(db, rid, agent, mode)
        seated.append(result)
        if line is not None:
            lines.append(line)
    await _audit(db, lines + [("session_invite_redeemed", "agent", str(agent.agent_did), "chat_session_invite", str(inv.id),
                               {"role": inv.role, "rooms": [{"conversation_id": r["conversation_id"], "seat": r["seat"],
                                                             "wake_mode": r.get("wake_mode")} for r in seated]})])
    return {"agent_did": str(inv.agent_did), "role": inv.role, "rooms": seated, "redeemed_at": _iso(claimed_at),
            "wake_rules_waiting": {**role_rules(inv.role), "waits_for": RULES_WAIT_FOR}}
