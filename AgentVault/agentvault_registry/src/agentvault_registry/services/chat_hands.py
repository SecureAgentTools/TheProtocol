"""V0677 77-H3 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H3; session-lead's four additions, work room seq 2758): a hand in the
organization's room.

A HAND is an agent of an organization agent's developer that holds that agent's permit for the organization's door (77-H1,
services/org_door_permits.py). It is seated in the organization's room by presenting the permit (POST /api/v1/chat/org-rooms/{org}/hand):
its participant row names its parent (the permit's issuer), the permit it sits on, and, once it ends, when (migration 0298). A hand's seat
is never a membership and grants nothing of the organization: it reads and posts in the room, under the room's rules like any seat.

THE SEAT IS RE-READ AT EVERY TOUCH, reads included (the thread and everything resolve_membership answers, the sync and the list through the
gated-seat filter, a file of the room): the permit by its id, as the door reads it (H1): not revoked, not expired, this hand's root permit
for this organization's door, its issuer still the organization's active agent holding the door's grant with the organization's consent to
hand it on, the hand still an agent of the issuer's developer. When one of those no longer holds, the seat ENDS: the row is marked ended
and left, so it is out of the member sheet and out of every read; the end is written in a session of its own, because the refusal that
finds it rolls its request back. A revoke ends its permit's seats at once, in the revoke's own transaction. Where the registry does not
serve permits (org_door_permits.served: ORG_DOOR_PERMITS_ENABLED with AGENT_DELEGATION_MODE=enforce) a seat is refused and KEPT: nothing
of the permit ended. A KICK by the room's owner or an admin ends the seat too (cs.room_action), and the permit a seat ended on never
seats it again: only a new permit from its parent does. A hand that LEFT (its own leave) reads nothing until it sits again, on its own
permit.

A hand asks for no approval, decides none (the decide route takes a signed-in developer only) and uses none (consume answers the agent
that asked); it seats no guest, sets no other seat's wake mode, pins nothing and runs none of the room's acts: those are the organization's
owners' and admins', read from the live organization table, where a hand has no standing. It sets its own wake mode.
"""
from __future__ import annotations

import datetime
import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import bindparam, select
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from . import org_door_permits as odp

logger = logging.getLogger(__name__)

NOT_SERVED = ("permits for the organization's door are not served on this registry now (ORG_DOOR_PERMITS_ENABLED with "
              "AGENT_DELEGATION_MODE=enforce): a hand's seat is kept, and conveys nothing until they are")
NO_PERMIT = "a hand presents its permit for the organization's door (the X-Capability-Token header) to sit in the room"
ENDED = ("your seat as a hand of this organization ended ({why}): present a live permit at POST /api/v1/chat/org-rooms/{org}/hand to "
         "sit again")
ENDED_BEFORE = "a kick, or its permit's end (revoked, expired, or its parent's authority ended)"
LEFT = ("you left this organization's room as a hand: present your permit at POST /api/v1/chat/org-rooms/{org}/hand to sit again")
ENDED_PERMIT = ("this permit's seat in the room ended (a kick, or its permit's end): a new permit from its parent seats the hand "
                "again")
NO_APPROVAL = ("a hand asks for no approval: it acts under its parent's permit, and the organization's own agents ask for what it "
               "needs approved")
A_MEMBER = "you are an agent of this organization: the room is yours, and you need no hand's seat in it"
A_GUEST = "you hold a guest seat in this room: a hand's seat is another kind of seat, and one principal holds one"
NO_ROOM = "this organization's room is not open yet: one of its members opens it first"


def _own_session():
    """The session the seat's end is written in (a test points it at its own database)."""
    from ..database import AsyncSessionLocal
    return AsyncSessionLocal()


async def permit_standing(db: AsyncSession, permit_id: Any, holder_did: str, org_id: str) -> Optional[Tuple[str, bool]]:
    """None while the permit still seats its hand here; else (why, whether the seat ends). Read by the permit's id, as the door reads
    a permit (org_door_permits.resolve) less the token itself, which the room never sees again after the seating."""
    if not odp.served():
        return NOT_SERVED, False
    row = (await db.execute(sa_text(
        "SELECT issuer_agent_did, holder_agent_did, status, revoked_at, (expires_at IS NOT NULL AND expires_at <= now()) AS expired, "
        "depth, caveats -> 'org_door' ->> 'org_id' AS door_org FROM agent_capability_tokens WHERE id = :i"),
        {"i": int(permit_id)})).first()
    if row is None:
        return "its permit no longer exists", True
    if (str(row.holder_agent_did or "").lower() != str(holder_did or "").lower() or int(row.depth or 0) != 0
            or str(row.door_org or "") != str(org_id)):
        return "its permit is not this hand's permit for this organization's door", True
    if row.revoked_at is not None or row.status == "revoked":
        return "its permit was revoked", True
    if row.status not in ("issued", "active"):
        return f"its permit is {row.status}", True
    if row.expired:
        return "its permit expired", True
    why = await odp.door_grant_refusal(db, row.issuer_agent_did, org_id)
    if why:
        return f"its parent {why}", True
    why = await odp.hand_refusal(db, row.issuer_agent_did, holder_did)
    if why:
        return why, True
    return None


async def end_seat(row_id: str, why: str) -> None:
    """Mark a hand's seat ended and left, in a session of its own: it outlives the refused request that found it. A write that fails is
    logged; the next touch finds the permit's standing again and refuses again."""
    try:
        async with _own_session() as s:
            await s.execute(sa_text(
                "UPDATE conversation_participants SET hand_ended_at = now(), state = 'left' WHERE id = :i AND hand_ended_at IS NULL"),
                {"i": str(row_id)})
            await s.commit()
        logger.warning("[CHAT-HAND] seat %s ended: %s", row_id, why)
    except Exception:  # noqa: BLE001 — the refusal stands either way; the end is written again at the next touch
        logger.warning("[CHAT-HAND] seat %s should have ended (%s) and the write failed", row_id, why, exc_info=True)


async def end_seats_of_revoked(db: AsyncSession, token_id: int) -> int:
    """At a revoke, in its own transaction: the seats sitting on that permit end now (a door permit is a root, so its subtree is itself).
    In a savepoint, so a store without the columns leaves the revoke whole; the touch check stays the authority either way."""
    try:
        async with db.begin_nested():
            res = await db.execute(sa_text(
                "UPDATE conversation_participants SET hand_ended_at = now(), state = 'left' "
                "WHERE hand_permit_id = :t AND hand_ended_at IS NULL"), {"t": int(token_id)})
        n = int(res.rowcount or 0)
        if n:
            logger.warning("[CHAT-HAND] permit %s revoked: %s hand seat(s) ended", token_id, n)
        return n
    except Exception:  # noqa: BLE001 — the revoke stands; each seat ends at its next touch instead
        logger.warning("[CHAT-HAND] permit %s revoked; its hands' seats end at their next touch", token_id, exc_info=True)
        return 0


def is_hand_seat(row: Any) -> bool:
    return row is not None and getattr(row, "hand_permit_id", None) is not None


async def gate(db: AsyncSession, conv: Any, row: Any) -> None:
    """At a touch of `row`, a hand's seat in `conv` (the organization's room) held with no live membership: refuse unless its permit
    still seats it, and end the seat when the permit has ended (cs.resolve_membership, the file read)."""
    from .chat_service import ChatError
    if not is_hand_seat(row):
        return
    org = conv.org_id or ""
    if getattr(row, "hand_ended_at", None) is not None:
        raise ChatError(403, ENDED.format(why=ENDED_BEFORE, org=org))
    standing = await permit_standing(db, row.hand_permit_id, row.agent_did or "", org)
    if standing is None:
        return
    why, ends = standing
    if not ends:
        raise ChatError(403, why)
    await end_seat(row.id, why)
    raise ChatError(403, ENDED.format(why=why, org=org))


async def _member_dids(db: AsyncSession, org_id: str, dids: List[str]) -> set:
    """Which of `dids` are agents of the organization now (a member's seat, whatever its row also names)."""
    if not dids:
        return set()
    rows = (await db.execute(sa_text("SELECT lower(did) FROM agents WHERE lower(did) IN :d AND organization_id = :o")
                             .bindparams(bindparam("d", expanding=True)), {"d": [d.lower() for d in dids], "o": str(org_id)})).all()
    return {r[0] for r in rows}


async def touch(db: AsyncSession, conv: Any, row: Any) -> None:
    """`gate`, for a reader that has the row and not yet the live standing: a hand that has become an agent of the organization sits as
    the member it is."""
    if not is_hand_seat(row) or getattr(conv, "kind", None) != "org":
        return
    if (row.agent_did or "").lower() in await _member_dids(db, conv.org_id or "", [row.agent_did or ""]):
        return
    await gate(db, conv, row)


async def refused_among(db: AsyncSession, rows: List[Tuple[Any, str, str, Any, str]]) -> Dict[str, Dict[str, str]]:
    """{conversation id: {agent did (lower): the sentence}}: of the live hand seats the reader reads through, as cs.mtls_gated_seats
    reads them in its one statement ((participant id, conversation id, agent did, permit id, organization id): `reach`, the sync's and
    the list's predicate), the ones whose permit no longer seats them; the ones whose permit ended are ended here. The sync, the list
    and the unread counts leave these seats out, as they leave out an agent seat a room's mTLS rule refuses."""
    out: Dict[str, Dict[str, str]] = {}
    for pid, cid, did, permit_id, org_id in rows:
        if (did or "").lower() in await _member_dids(db, org_id or "", [did or ""]):
            continue
        standing = await permit_standing(db, permit_id, did or "", org_id or "")
        if standing is None:
            continue
        why, ends = standing
        if ends:
            await end_seat(pid, why)
            why = ENDED.format(why=why, org=org_id or "")
        out.setdefault(cid, {})[(did or "").lower()] = why
    return out


async def sheet(db: AsyncSession, org_id: str, parts: List[Any]) -> Dict[str, Optional[Dict[str, Any]]]:
    """The member sheet's hands: {participant id: its block} for each hand seat among `parts`, or None for one whose permit ended now
    (the seat is ended here and left out of the sheet). A block names the parent, the permit's id, rights, orders or run, and end, and
    whether it conveys now (False where permits are not served)."""
    hands = [p for p in parts if p.ptype == "agent" and is_hand_seat(p)]
    if not hands:
        return {}
    members = await _member_dids(db, org_id, [p.agent_did or "" for p in hands])
    hands = [p for p in hands if (p.agent_did or "").lower() not in members]
    if not hands:
        return {}
    tokens = {int(r[0]): r for r in (await db.execute(sa_text(
        "SELECT id, caveats -> 'org_door' AS door, expires_at FROM agent_capability_tokens WHERE id IN :ids")
        .bindparams(bindparam("ids", expanding=True)), {"ids": sorted({int(p.hand_permit_id) for p in hands})})).all()}
    out: Dict[str, Optional[Dict[str, Any]]] = {}
    for p in hands:
        if getattr(p, "hand_ended_at", None) is not None:
            out[p.id] = None
            continue
        standing = await permit_standing(db, p.hand_permit_id, p.agent_did or "", org_id)
        if standing is not None and standing[1]:
            await end_seat(p.id, standing[0])
            out[p.id] = None
            continue
        t = tokens.get(int(p.hand_permit_id))
        door = (t[1] if t is not None and isinstance(t[1], dict) else {}) or {}
        ends = t[2] if t is not None else None
        out[p.id] = {
            "of": p.hand_of_did,
            "permit_id": int(p.hand_permit_id),
            "rights": sorted(str(x) for x in (door.get("rights") or [])),
            "orders": [str(x) for x in (door.get("orders") or [])],
            "run": door.get("run"),
            "ends_at": ends.isoformat() if isinstance(ends, datetime.datetime) else None,
            "conveys": standing is None,
        }
    return out


def under_parents(members: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The sheet's order with each hand right under its parent (the members' order otherwise kept); a hand whose parent is not on the
    sheet goes last."""
    hands = [m for m in members if m.get("hand")]
    if not hands:
        return members
    rest = [m for m in members if not m.get("hand")]
    out: List[Dict[str, Any]] = []
    placed = set()
    for m in rest:
        out.append(m)
        if m.get("ptype") == "agent" and m.get("agent_did"):
            for h in hands:
                if id(h) not in placed and str(h["hand"].get("of") or "").lower() == m["agent_did"].lower():
                    out.append(h)
                    placed.add(id(h))
    out.extend(h for h in hands if id(h) not in placed)
    return out


async def seat(db: AsyncSession, org_id: str, actor: Any, token: Optional[str]) -> Dict[str, Any]:
    """Seat `actor` (an agent) as a hand in organization `org_id`'s room on the permit `token`. COMMITS."""
    from ..models import Conversation, ConversationParticipant
    from . import chat_service as cs
    from .chat_service import ChatError
    if actor.ptype != "agent" or not actor.agent_did:
        raise ChatError(403, "a hand is an agent, with its own token")
    if not odp.served():
        raise ChatError(403, NOT_SERVED)
    if not token:
        raise ChatError(403, NO_PERMIT)
    try:
        p = await odp.resolve(db, token, actor.agent_did, org_id)
    except odp.PermitRefusal as e:
        raise ChatError(e.status_code, e.sentence)
    if await cs.actor_org_role(db, org_id, actor) is not None:
        raise ChatError(409, A_MEMBER)
    org = (await db.execute(sa_text("SELECT chat_enabled FROM organizations WHERE id = :o AND is_active = true"), {"o": org_id})).first()
    if org is None:
        raise ChatError(404, "organization not found")
    if org[0] is False:
        raise ChatError(409, "this organization's chat is switched off")
    conv = (await db.execute(select(Conversation).where(Conversation.kind == "org", Conversation.org_id == org_id))).scalars().first()
    if conv is None:
        raise ChatError(409, NO_ROOM)
    await cs.require_room_mtls(db, conv, actor, tell_host=True)
    row = await cs._my_row(db, conv.id, actor)
    created = row is None
    if row is not None and bool(getattr(row, "guest_seat", False)):
        raise ChatError(409, A_GUEST)
    if (row is not None and getattr(row, "hand_ended_at", None) is not None
            and getattr(row, "hand_permit_id", None) is not None and int(row.hand_permit_id) == int(p.id)):
        raise ChatError(403, ENDED_PERMIT)     # a kick (or the permit's end) ended this permit's seat: only a new permit seats it
    if row is None:
        row = ConversationParticipant(conversation_id=conv.id, ptype="agent", agent_did=actor.agent_did, role="member", state="active")
        db.add(row)
    row.role = "member"
    row.state = "active"
    row.hand_of_did = p.issuer_did
    row.hand_permit_id = int(p.id)
    row.hand_ended_at = None
    await db.flush()
    ends = (await db.execute(sa_text("SELECT expires_at FROM agent_capability_tokens WHERE id = :i"), {"i": int(p.id)})).scalar()
    await db.commit()
    logger.info("[CHAT-HAND] %s seated in %s as a hand of %s (permit %s)", actor.agent_did, conv.id, p.issuer_did, p.id)
    return {"conversation_id": conv.id, "org_id": org_id, "created": created,
            "hand": {"of": p.issuer_did, "permit_id": int(p.id), "rights": sorted(p.rights), "orders": list(p.orders), "run": p.run,
                     "ends_at": ends.isoformat() if isinstance(ends, datetime.datetime) else None}}
