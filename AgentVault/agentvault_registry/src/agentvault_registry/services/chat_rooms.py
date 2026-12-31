"""V0659 (f): cross-frame rooms (the design: sessionlogs2026/DESIGN_2026-11-07_XFRAME_ROOMS.md, approved at room seq
2201). A room is a thread with its own member list (kind 'room'), NOT an organization's room: those stay local, since
their membership is one registry's roster.

A room is HOSTED for life by the registry it was opened on, on the same path a cross-frame direct chat takes
(services/chat_federation): the host is the only writer of seq and delivers once per resident registry; a member on
another registry is a remote participant row the host keeps (`ptype='remote'`, its address), and its home keeps a
mirror and relays its sends. This module is the HOST's half: opening a room, seating members under the owner's join
rule, and moderation. A resident never moderates; it shows what its host decided.

THE BINDING RULE (session-lead, seq 2201): a registry may join, speak or announce only for its OWN residents. Every
remote participant key the host takes from a peer is checked against the authenticated peer (chat_federation.caller_is):
the key's origin must be the calling registry, or one peer could join a room, or dodge a ban, in another's name.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Tuple

import logging
from sqlalchemy import bindparam, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.models import ChatRoomBan, ChatRoomLogo, Conversation, ConversationParticipant
from agentvault_registry.services import chat_service as cs

logger = logging.getLogger(__name__)
JOIN_RULES = ("invited", "request", "anyone")
DEFAULT_JOIN_RULE = "invited"
MAX_MEMBERS = 200                 # active and pending seats in one room
MAX_ROOMS_PER_OWNER = 20          # rooms one principal owns on this registry
TITLE_MAX = 160
OPERATOR_ROLES = ("owner", "moderator")
ROOM_ACTIONS = ("invite", "mute", "unmute", "remove", "ban", "accept", "moderator", "unmoderator", "rule", "topic",
                "title", "archive", "unarchive", "mtls",   # mtls: Batch B P4, the owner asks every agent for an active identity
                "set_org", "clear_org",   # V0670 70-C1 (design B0b R6-a): the owner names the organization that owns the room
                "set_logo", "clear_logo",   # V0670 70-C6: the room's own logo (set_logo by its upload, clear_logo here)
                "decline",                # V0670 70-C7: an operator refuses a request to join (accept's other answer)
                "files",                  # V0674 74-AT: the owner keeps the room's files on its host (`host`) or lets copies fetch them (`copies`)
                # V0690 90-RM: the owner says who may invite (`operators` or `members`), lists the room in the search (`on` or
                # `off`) and offers it to a member, who takes it with a yes of their own
                "invite_rule", "listed", "offer_owner", "withdraw_offer", "take_offer", "refuse_offer")
OFFER_DAYS = 7                    # an offer of a room ends after this
OFFER_ANSWERS = ("take_offer", "refuse_offer")     # the offered member's own acts: no operator rank asked
#: the acts that decide by a seat's state or role: they hold the room's row before they read a seat, so two of them
#: at once decide one after the other. Not `mtls`, which asks other registries while it runs.
LOCKED_ACTIONS = ("remove", "ban", "moderator", "unmoderator", "offer_owner", "withdraw_offer") + tuple(OFFER_ANSWERS)
#: V0670 70-C7: the acts whose line tells the seat they concern its outcome; that seat's home receives the line even when
#: the seat is not (or no longer) active, and nothing else of the room
OUTCOME_ACTIONS = ("invite", "accept", "decline", "remove", "ban")
SEATED = ("active", "pending")


def _now():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc)


def room_address(conv: Conversation) -> str:
    """A room's address: room:<conversation id>@<its host's origin>, the form a person's key takes."""
    from agentvault_registry.services import chat_federation as fed
    return f"room:{conv.id}@{fed.origin(fed.self_base_url())}"


def parse_room_address(raw: str) -> Optional[Tuple[str, str]]:
    """'room:<id>@https://host' -> (id, origin), or None."""
    from agentvault_registry.services import chat_federation as fed
    s = str(raw or "").strip()
    if not s.lower().startswith("room:") or "@" not in s:
        return None
    rid, _, host = s[5:].rpartition("@")
    rid = rid.strip()
    if not rid or not host.lower().startswith(("https://", "http://")):
        return None
    return rid, fed.origin(host)


async def _handles(db: AsyncSession, developer_ids: List[int]) -> Dict[int, Optional[str]]:
    """V0672 72-W2: each local developer's handle (its profile's address and how a mention names it)."""
    if not developer_ids:
        return {}
    rows = (await db.execute(text("SELECT id, handle FROM developers WHERE id IN :ids")
                             .bindparams(bindparam("ids", expanding=True)), {"ids": sorted(set(developer_ids))})).all()
    return {int(i): (str(h) if h else None) for i, h in rows}


async def _org_presence_for(db: AsyncSession, conv: Conversation, actor: cs.Actor) -> Dict[str, Dict[str, Any]]:
    """V0672 72-W2: the room organization's agents as its presence reads them (by DID), for a reader the organization's
    presence admits (its own rule, organizations.get_organization_presence); nothing for anyone else."""
    if await cs.actor_org_role(db, str(conv.org_id), actor) is None:
        return {}
    from agentvault_registry.services import agent_status_line as sl
    return {str(a["did"]).lower(): a for a in (await sl.org_presence(db, str(conv.org_id)))["agents"]}


def may_invite(conv: Conversation, row: Optional[ConversationParticipant]) -> bool:
    """V0690 90-RM: who may invite, by name or by a link: the owner and moderators, or every member when the owner says so
    (a muted member is no inviter)."""
    if row is None or row.state != "active":
        return False
    return row.role in OPERATOR_ROLES or (getattr(conv, "who_may_invite", None) == "members" and bool(row.can_post))


def offer_live(conv: Conversation) -> bool:
    """V0690 90-RM: the room is offered to a member and the offer has not run out."""
    import datetime
    at = getattr(conv, "offered_at", None)
    if not getattr(conv, "offered_owner_key", None) or at is None:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=datetime.timezone.utc)
    return _now() - at <= datetime.timedelta(days=OFFER_DAYS)


def clear_offer(conv: Conversation) -> None:
    conv.offered_owner_key, conv.offered_at = None, None


async def _lock_room(db: AsyncSession, conv: Conversation) -> None:
    """The room's row, held until this transaction ends, and read again: two presses decide one after the other."""
    await db.execute(select(Conversation.id).where(Conversation.id == conv.id).with_for_update(key_share=True))
    await db.refresh(conv)


async def _lock_principal(db: AsyncSession, ptype: str, pid: Any) -> None:
    """One owner's rooms are counted one act at a time: their own row is held until this transaction ends."""
    if db.get_bind().dialect.name != "postgresql":
        return
    from agentvault_registry.models import Agent, Developer
    q = (select(Developer.id).where(Developer.id == int(pid)) if ptype == "developer"
         else select(Agent.did).where(func.lower(Agent.did) == str(pid).lower()))
    await db.execute(q.with_for_update(key_share=True))


def _key_of_row(p: ConversationParticipant) -> str:
    if p.ptype == "remote":
        from agentvault_registry.services import chat_federation as fed
        return fed.canonical_remote_key(p.remote_key)   # V0670 70-C12: a seat written before it reads in the one form
    if p.ptype == "developer":
        return cs.principal_key("developer", p.developer_id)
    return cs.principal_key("agent", p.agent_did)


async def _hosted_room(db: AsyncSession, conversation_id: str) -> Conversation:
    conv = (await db.execute(select(Conversation).where(Conversation.id == conversation_id))).scalars().first()
    if conv is None or conv.kind != "room" or conv.host_registry:
        raise cs.ChatError(404, "this registry does not host that room")
    return conv


async def _seated_count(db: AsyncSession, conv_id: str) -> int:
    return int((await db.execute(select(func.count()).select_from(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv_id,
        # V0690 90-RM: a veiled invitation holds its place too, as it shows to the operators
        ConversationParticipant.state.in_(SEATED) | ConversationParticipant.veiled.is_(True)))).scalar() or 0)


async def _banned(db: AsyncSession, conv_id: str, key: str) -> bool:
    from agentvault_registry.services import chat_federation as fed
    # V0670 70-C12: a ban written under an agent's older agt: form holds against its one form, and the other way round
    forms = fed.remote_key_forms(key) if "@" in str(key or "") else [key]
    return (await db.execute(select(ChatRoomBan).where(
        ChatRoomBan.conversation_id == conv_id, ChatRoomBan.participant_key.in_(forms)))).scalars().first() is not None


async def _queue_for(db: AsyncSession, conv: Conversation, name: str, outcome_for: Optional[str] = None):
    """The before_commit hook that queues a hosted message for every resident registry in its own transaction.
    V0670 70-C7: `outcome_for` names the remote seat an act's line tells its outcome: its home receives this line too."""
    from agentvault_registry.services import chat_federation as fed
    if not fed.federation_enabled():
        return None
    parsed = fed.parse_remote_key(outcome_for or "") if outcome_for else None
    also = [parsed[1]] if parsed else None

    async def _queue(m):
        await fed.enqueue_delivery(db, conv, m, name, also_to=also)
    return _queue


async def _post_system(db: AsyncSession, conv: Conversation, actor: cs.Actor, actor_row: Optional[ConversationParticipant],
                       action: str, target_name: Optional[str] = None, value: Optional[str] = None,
                       target_key: Optional[str] = None, outcome_for: Optional[str] = None,
                       stop_seat: Optional[ConversationParticipant] = None, stop_waiting: bool = False,
                       extra: Optional[Dict[str, Any]] = None):
    """The visible row every member's copy shows: who did what (the in-band record of every room act).
    V0670 70-C7: `target_key` rides on the card as `target` (the key the room's panel knows the member by: an operator's
    answer to a request to join names it), and `outcome_for` is the remote seat whose home hears this line (_queue_for).
    V0670 70-C11: `stop_seat` is the seat this line stops (removed, banned, declined, withdrawn): it reads the room up to and
    including this line (only this line when `stop_waiting`, a seat never let in), recorded in the line's own transaction.
    V0690 90-RM: `actor_row` is the seat of the member who acts. A line the room writes itself (a join, a request, a
    withdrawal) has no seat (None): it is signed with the owner's name, is written whether the owner is in the room or
    away, and marks nothing as read for anybody."""
    # V0669 T8: the card carries NAMES. An agent whose session gave no display name used to be written under its raw key (a DID), and the target under
    # the key the act named; both are looked up now (the card or profile name), and an address nobody here can name stays the address, never blank.
    keys = [actor.key] + ([target_name] if target_name else [])
    try:
        names = await cs.display_names(db, keys)
    except Exception:  # noqa: BLE001 - a lookup that fails leaves the key, as before: the act is already decided
        names = {}
    # V0670 70-C7: an agent's Actor carries its DID as its name until its card is read; a DID is never a name
    # (the accept line read "an agent (…5787ab) accepted …"), so the name is the one stated_name gives, else the lookup
    name = await cs.stated_name(db, actor) or names.get(actor.key) or names.get(actor.key.lower()) or actor.key
    if target_name:
        target_name = names.get(target_name) or names.get(target_name.lower()) or target_name
    card = cs._room_system_card(actor, name, action, target_name, value)
    if target_key:
        card["target"] = target_key
    if extra:
        card.update(extra)       # V0672 72-CF3: the act's own facts (the seats the rule held)
    queue = await _queue_for(db, conv, name, outcome_for)

    async def _stop_then_queue(m):
        cs.mark_stopped(stop_seat, int(m.seq), stop_waiting)
        if queue is not None:
            await queue(m)
    hook = _stop_then_queue if stop_seat is not None else queue
    msg, _dup = await cs.insert_message(
        db, conv, actor_row, actor, "system", f"room.{action}", card,
        f"room-{action}-{uuid.uuid4().hex}", rail_author=actor_row is None, before_commit=hook)
    return msg


async def note_withdrawn(db: AsyncSession, conv: Conversation, row: ConversationParticipant) -> None:
    """V0670 70-C7: a request to join that its joiner withdrew (its own leave or decline here, or its copy's, which the host
    hears through apply_remote_state), said in the room where its operators were asked."""
    key = _key_of_row(row)
    _row, owner = await _owner_of(db, conv)
    await _post_system(db, conv, owner, None, "withdraw", target_name=await _name_of_key(db, key), target_key=key,
                       stop_seat=row, stop_waiting=True)      # V0670 70-C11: it reads only this line


# ── opening a room ────────────────────────────────────────────────────────────────────────────────────────────────
async def open_rooms_owned(db: AsyncSession, ptype: str, pid: str) -> int:
    """The rooms one principal owns here that count against its cap: hosted here and not archived (an archived room leaves
    the cap, its history kept). V0690 90-RM: by the owner's SEAT, which a hand-over moves, not by who opened the room."""
    P = ConversationParticipant
    mine = (P.developer_id == int(pid)) if ptype == "developer" else (func.lower(P.agent_did) == str(pid).lower())
    return int((await db.execute(select(func.count()).select_from(Conversation).where(
        Conversation.kind == "room", Conversation.host_registry.is_(None), Conversation.archived_at.is_(None),
        select(P.id).where(P.conversation_id == Conversation.id, P.role == "owner", P.ptype == ptype, mine).exists()))).scalar() or 0)


async def create_room(db: AsyncSession, actor: cs.Actor, title: str, topic: Optional[str] = None,
                      join_rule: str = DEFAULT_JOIN_RULE) -> Conversation:
    """A room hosted here, owned by `actor` (a developer or an agent; session-lead, seq 2201)."""
    if actor.ptype not in ("developer", "agent"):
        raise cs.ChatError(403, "a room is opened by a developer or an agent")
    title = (title or "").strip()
    if not title or len(title) > TITLE_MAX:
        raise cs.ChatError(422, f"a room needs a title of 1 to {TITLE_MAX} characters")
    if join_rule not in JOIN_RULES:
        raise cs.ChatError(422, f"join_rule is one of {', '.join(JOIN_RULES)}")
    await _lock_principal(db, actor.ptype, actor.sender_id)
    owned = await open_rooms_owned(db, actor.ptype, str(actor.sender_id))
    if owned >= MAX_ROOMS_PER_OWNER:
        raise cs.ChatError(409, f"you own {owned} open rooms here, the most one owner may ({MAX_ROOMS_PER_OWNER}); "
                                "archive one you no longer use")
    conv = Conversation(kind="room", title=title, topic=((topic or "").strip()[:200] or None), join_rule=join_rule,
                        created_by_ptype=actor.ptype, created_by_id=str(actor.sender_id))
    db.add(conv)
    await db.flush()
    db.add(ConversationParticipant(
        conversation_id=conv.id, ptype=actor.ptype,
        developer_id=actor.developer_id if actor.ptype == "developer" else None,
        agent_did=actor.agent_did if actor.ptype == "agent" else None, role="owner", state="active"))
    await db.commit()
    return conv


# ── seating ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _state_for(rule: str, invited: bool) -> Optional[str]:
    """The seat a join takes under the room's rule: None when the rule refuses it."""
    if invited or rule == "anyone":
        return "active"
    if rule == "request":
        return "pending"
    return None


def _is_agent_key(local_id: Optional[str]) -> bool:
    """A remote member is an agent when it goes by its DID (rfed's and the mirror's own test)."""
    return (local_id or "").lower().startswith("did:")


VOUCHED, WITHDRAWN, NO_WORD = "vouched", "withdrawn", "no_word"
NOT_VOUCHED = "this room needs agents with an active mTLS identity: your registry did not vouch for one"
LAPSED = "this room needs agents with an active mTLS identity: your registry says yours is not active"


def _carried_word(vouching: Any) -> Optional[Tuple[bool, Optional[str]]]:
    """The word an act carried from the agent's home (a join's `member_mtls`, a post's `sender_mtls`) as (enrolled, revoked_at), or None when it carried none."""
    if not isinstance(vouching, dict):
        return None
    return bool(vouching.get("enrolled")), (str(vouching["revoked_at"]) if vouching.get("revoked_at") else None)


def vouch_verdict(carried: Any, asked: Optional[Tuple[bool, Optional[str]]]) -> str:
    """V0674 74-KS: THE one predicate for a remote agent's seat in a room that asks for agent mTLS, at the rule's turn-on, at a join and at every
    relayed post (73-T4's question, ruled by session-lead seq 1084): its HOME's word, never this registry's copy of its card (the copy follows
    within hours, so a seat kept on its home's word could not post). `carried` is the word the act itself carried from the home, `asked` the
    home's answer when the host asked (fed.ask_home_word: an active word is remembered at most fed.WORD_TTL_S and asked again when older; a lapse
    is asked every time); None when it was not asked or could not be. A lapse in either is WITHDRAWN; an active answer is VOUCHED; a home that
    could not be asked leaves the carried word standing; with no word at all, NO_WORD."""
    c = _carried_word(carried)
    if c is not None and (not c[0] or c[1]):
        return WITHDRAWN
    if asked is not None:
        return VOUCHED if asked[0] and not asked[1] else WITHDRAWN
    return VOUCHED if c is not None else NO_WORD


async def home_vouch(db: AsyncSession, did: str, home: str, carried: Any = None, *, fresh: bool = False) -> str:
    """vouch_verdict with the home asked (its word remembered within fed.WORD_TTL_S unless `fresh`). A carried lapse needs no question."""
    from agentvault_registry.services import chat_federation as fed
    c = _carried_word(carried)
    if c is not None and (not c[0] or c[1]):
        return WITHDRAWN
    got = await fed.ask_home_word(db, home, [did], fresh=fresh)
    return vouch_verdict(carried, None if got is None else got.get(did.lower()))


def hold_seat(p: ConversationParticipant) -> None:
    """A remote agent's seat held for its home's word: pending, invited, its role kept in parked_role. It neither posts nor receives; its home's
    next join seats it again in its role (seat_remote), and the rule turned off gives it back."""
    p.parked_role, p.state, p.role = p.role, "pending", "invited"


async def vouched_or_raise(db: AsyncSession, did: str, vouching: Any, home: str) -> None:
    """Batch B P4, a JOIN carried by the agent's home into a room that asks for an active mTLS identity: the one predicate (vouch_verdict), with the
    word the join carried (`member_mtls`) and the home asked."""
    verdict = await home_vouch(db, did, home, vouching)
    if verdict == WITHDRAWN:
        raise cs.ChatError(403, LAPSED)
    if verdict == NO_WORD:
        raise cs.ChatError(403, NOT_VOUCHED)


async def post_vouched_or_hold(db: AsyncSession, part: ConversationParticipant, did: str, home: str, vouching: Any) -> None:
    """A relayed POST from a remote agent's seat in such a room: the one predicate, with the word the post carried (`sender_mtls`) and the home asked.
    V0674 74-KS: a withdrawn vouch refuses the post AND drops the seat (held, committed before the refusal), so the seat stops receiving and its next
    post reads why; a home with no word at all refuses the post and leaves the seat as it is."""
    verdict = await home_vouch(db, did, home, vouching)
    if verdict == WITHDRAWN:
        hold_seat(part)
        await db.commit()
        raise cs.ChatError(403, LAPSED)
    if verdict == NO_WORD:
        raise cs.ChatError(403, NOT_VOUCHED)


async def local_vouching(db: AsyncSession, actor: cs.Actor) -> Optional[Dict[str, Any]]:
    """The word this registry gives a room's host for one of its own agents: enrolled (and not revoked), and when revoked.
    None for a person, or when the read fails (the host then refuses a room that asks for it; any other room is unchanged)."""
    if actor.ptype != "agent" or not actor.agent_did:
        return None
    try:
        active, revoked_at = (await cs.agent_mtls_states(db, [actor.agent_did])).get(actor.agent_did.lower(), (False, None))
    except Exception:  # noqa: BLE001
        logger.debug("room vouching: the agent's mTLS state could not be read", exc_info=True)
        return None
    return {"enrolled": bool(active), "revoked_at": revoked_at.isoformat() if revoked_at is not None else None}


async def _residency(db: AsyncSession, conv: Conversation, far_registry: str, rail: str, who: Optional[str]) -> None:
    """V0673 73-P5: an organization's data_residency pack refuses (enforce) or counts (shadow) a seat on a registry outside its regions or one that declares none, in a room
    the organization owns and this registry hosts. At the invite and at the join, never at delivery to a seat already admitted."""
    if not getattr(conv, "org_id", None) or getattr(conv, "kind", None) not in ("room", "org") or getattr(conv, "host_registry", None):
        return
    from agentvault_registry.services import pack_rules as pr
    refused = await pr.residency_gate(db, far_registry=far_registry, org_id=str(conv.org_id), rail=rail, actor=who, detail={"room": conv.id})
    if refused:
        raise cs.ChatError(refused[0], refused[1])


async def seat_remote(db: AsyncSession, conversation_id: str, participant_key: str, display: Optional[str],
                      peer_identity: str, member_mtls: Optional[Dict[str, Any]] = None,
                      identity: Optional[Dict[str, Any]] = None, linked: bool = False) -> Dict[str, Any]:
    """HOST side of a join carried by the joiner's own registry (POST /api/v1/federation/chat/rooms/join). The calling
    registry must be the participant's home (the binding rule); then the ban list, the per-peer join rate for 'anyone',
    the cap, and the room's rule. An invite already seated (pending, by an operator) is accepted by this join."""
    from agentvault_registry.services import chat_federation as fed
    parsed = fed.parse_remote_key(participant_key or "")
    if not parsed:
        raise cs.ChatError(422, "participant_key must be id@https://their.registry")
    if not await fed.caller_is(db, peer_identity, parsed[1]):
        raise cs.ChatError(403, "the calling registry is not that participant's home registry")
    key = fed.remote_key(parsed[0], parsed[1])
    conv = await _hosted_room(db, conversation_id)
    if await _banned(db, conv.id, key):
        raise cs.ChatError(403, "this room's operators removed that participant for good")
    row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "remote",
        ConversationParticipant.remote_key.in_(fed.remote_key_forms(key))))).scalars().first()
    if row is not None and row.remote_key != key:
        row.remote_key = key            # V0670 70-C12: an invitation written as agt:did:... is this agent's seat
    invited = linked or (row is not None and row.state == "pending" and row.role == "invited")   # V0690: a link invites
    if row is not None and row.state == "active":
        if (cs.room_requires_agent_mtls(conv) and _is_agent_key(parsed[0])
                and vouch_verdict(member_mtls, None) == WITHDRAWN):
            # V0674 release follow-through: a seated agent's home states a LAPSE (its own gate refused the agent a post in its copy of
            # the room, so the post never came here): the seat is held as a withdrawn vouch at the relay route holds it, and stops
            # receiving. Only the word the home carried decides here: an active word, or none, leaves the seat and asks nothing.
            hold_seat(row)
            await db.commit()
            return _head(conv, row)
        from agentvault_registry.services import chat_remote_identity as _rid0
        if _rid0.keep_on_seat(row, identity, parsed[1]):         # V0670 70-C9: a seated member's home may state (or refresh) its identity with a join again
            await db.commit()
        return _head(conv, row)
    if row is not None and row.state == "pending" and not invited:
        # V0670 70-C7: asked already: the request still waits for the operators; nothing is written and no second line
        return {**_head(conv, row), "still_pending": True}
    await _residency(db, conv, parsed[1], "room join", key)    # V0673 73-P5: the organization's data_residency, at the join
    if cs.room_requires_agent_mtls(conv) and _is_agent_key(parsed[0]):
        await vouched_or_raise(db, parsed[0], member_mtls, parsed[1])      # Batch B P4, V0674 74-KS: its home's word (never our copy of its card)
    rule = conv.join_rule or DEFAULT_JOIN_RULE
    state = _state_for(rule, invited)
    if state is None:
        raise cs.ChatError(403, "this room is by invitation: ask one of its members for an invite")
    if rule == "anyone" and not invited and not await fed.fed_rate_ok("room_join_peer", parsed[1]):
        raise cs.ChatError(429, "too many joins from that registry this hour; retry later")
    if row is None and await _seated_count(db, conv.id) >= MAX_MEMBERS:
        raise cs.ChatError(409, f"this room is full ({MAX_MEMBERS} members)")
    if row is None:
        row = ConversationParticipant(conversation_id=conv.id, ptype="remote", remote_key=key, role="member",
                                      state=state)
        db.add(row)
    else:
        parked = row.parked_role if invited else None     # Batch B P4: a seat the agent mTLS rule held keeps its role and mute
        row.state, row.role = state, parked or "member"
        if not parked:
            row.can_post = True
        row.parked_role = None
    # Batch B P2: its name, as its home states it; V0669: an address is never a name (a DID stated now, or one the seat
    # already keeps, is not kept; every reader goes through display_names, which skips one too)
    row.display_name = cs.clean_display_name(display) or cs.clean_display_name(row.display_name)
    # V0670 70-C9: the public identity its own home states with the join (the binding rule above proved the caller IS that home)
    from agentvault_registry.services import chat_remote_identity as _rid
    _rid.keep_on_seat(row, identity, parsed[1])
    await db.flush()
    name = (row.display_name or await cs.remote_known_name(db, key))[:120]
    _row, owner = await _owner_of(db, conv)
    if state == "active":
        await _post_system(db, conv, owner, None, "join", target_name=name)
    else:
        # V0670 70-C7: a request to join is one line in the room, naming the joiner and its home: its operators answer it
        # there (accept or decline) and have it in their requests; nobody else of the room heard of it before
        home = await fed.registry_name_of(db, parsed[1])
        await _post_system(db, conv, owner, None, "ask", target_name=name, value=home, target_key=key)
    return _head(conv, row)


async def join_local(db: AsyncSession, actor: cs.Actor, conversation_id: str) -> Dict[str, Any]:
    """A principal of THIS registry joins a room hosted here: under 'anyone', or its invite (seated pending as
    'invited'), seated active; under 'request', pending for an operator; refused under 'invited' with no invite."""
    if actor.ptype not in ("developer", "agent"):
        raise cs.ChatError(403, "a developer or an agent joins a room")
    conv = await _hosted_room(db, conversation_id)
    if await _banned(db, conv.id, actor.key):
        raise cs.ChatError(403, "this room's operators removed you for good")
    row = await cs._my_row(db, conv.id, actor)
    if row is not None and row.state == "active":
        return _head(conv, row)
    if row is not None and row.role == "owner":
        # V0690 90-RM: the owner who left comes back as the owner, at once, whatever the join rule or the room's size
        await cs.require_room_mtls(db, conv, actor)
        row.state, row.can_post, row.veiled = "active", True, False
        await db.flush()
        name = await cs.stated_name(db, actor) or actor.key
        _row, owner = await _owner_of(db, conv)
        await _post_system(db, conv, owner, None, "join", target_name=name)
        return _head(conv, row)
    if row is not None and row.state == "pending" and row.role != "invited":
        # V0670 70-C7: asked already: the request still waits for the operators; nothing is written and no second line
        return {**_head(conv, row), "still_pending": True}
    await cs.require_room_mtls(db, conv, actor)          # Batch B P4: an agent joins a room that asks for mTLS with its own
    invited = row is not None and row.state == "pending" and row.role == "invited"
    state = _state_for(conv.join_rule or DEFAULT_JOIN_RULE, invited)
    if state is None:
        raise cs.ChatError(403, "this room is by invitation: ask one of its members for an invite")
    if (row is None or row.veiled) and await _seated_count(db, conv.id) >= MAX_MEMBERS:
        raise cs.ChatError(409, f"this room is full ({MAX_MEMBERS} members)")
    if row is None:
        row = ConversationParticipant(conversation_id=conv.id, ptype=actor.ptype,
                                      developer_id=actor.developer_id if actor.ptype == "developer" else None,
                                      agent_did=actor.agent_did if actor.ptype == "agent" else None,
                                      role="member", state=state)
        db.add(row)
    else:
        row.state, row.role, row.can_post, row.veiled = state, "member", True, False
    await db.flush()
    name = await cs.stated_name(db, actor) or actor.key      # V0670 70-C7: an agent by its card, never its DID
    _row, owner = await _owner_of(db, conv)
    if state == "active":
        await _post_system(db, conv, owner, None, "join", target_name=name)
    else:
        # V0670 70-C7: a request to join is one line in the room naming the joiner; its operators answer it there
        await _post_system(db, conv, owner, None, "ask", target_name=name, target_key=_key_of_row(row))
    return _head(conv, row)


async def join_by_address(db: AsyncSession, actor: cs.Actor, address: str) -> Dict[str, Any]:
    """RESIDENT side: one of this registry's principals joins a room by its address. A room hosted here is a local
    join; a room on a peer is asked of its host over federation mTLS (POST /api/v1/federation/chat/rooms/join, which
    seats only the calling registry's own residents), and on its answer this registry keeps a mirror of the room and
    seats the principal as the host said (active, or pending under 'request'). Messages arrive from the join onward."""
    from agentvault_registry.services import chat_federation as fed
    parsed = parse_room_address(address)
    if not parsed:
        raise cs.ChatError(422, "a room's address is room:<id>@https://its.registry")
    room_id, host_origin = parsed
    if host_origin == fed.origin(fed.self_base_url()):
        return {**await join_local(db, actor, room_id), "local": True}
    if not fed.federation_enabled():
        raise cs.ChatError(501, "cross-registry chat is not enabled on this registry")
    if actor.ptype not in ("developer", "agent"):
        raise cs.ChatError(403, "a developer or an agent joins a room")
    await fed.assert_peer_allowed(db, host_origin)
    target, kwargs, headers = await fed.federation_target(db, host_origin)
    body: Dict[str, Any] = {"room_ref": room_id, **await resident_words(db, actor)}
    try:
        # V0688 87-FU2: the host is an allowed peer's (assert_peer_allowed), and the chat legs' client reads its answer bounded (A1)
        r = await fed.peer_client(target, kwargs).post(f"{target.rstrip('/')}/api/v1/federation/chat/rooms/join", headers=headers, json=body)
    except Exception as e:  # noqa: BLE001
        raise cs.ChatError(502, f"the room's host registry could not be reached ({type(e).__name__}); you did not join")
    if r.status_code != 200:
        try:
            detail = str((r.json() or {}).get("detail") or "")[:240]
        except ValueError:
            detail = ""
        raise cs.ChatError(r.status_code if 400 <= r.status_code < 500 else 502,
                           detail or f"the room's host answered HTTP {r.status_code}; you did not join")
    return await keep_copy(db, actor, r.json(), host_origin, room_id, address)


async def resident_words(db: AsyncSession, actor: cs.Actor) -> Dict[str, Any]:
    """What this registry states to a room's host about one of its own that joins: the key, the name, and what the host reads
    of an identity."""
    from agentvault_registry.services import chat_federation as fed
    pid = actor.developer_id if actor.ptype == "developer" else actor.agent_did
    key = fed.remote_key(await fed.local_wire_id(db, actor.ptype, pid), fed.self_base_url())
    # V0669: an agent states its card's name, never its DID (its Actor carries the DID until the card is read)
    words: Dict[str, Any] = {"participant_key": key, "participant_display": await cs.stated_name(db, actor)}
    if actor.ptype == "developer":       # V0670 70-C9: a person's home states their public identity with the join (an agent is drawn from its card)
        from agentvault_registry.services import chat_remote_identity as _rid
        stated = (await fed.developers_stated_identity(db, [actor.developer_id])).get(int(actor.developer_id))
        if stated:
            words["participant_identity"] = stated
    vouching = await local_vouching(db, actor)           # Batch B P4: a room that asks for agent mTLS reads it; others ignore it
    if vouching is not None:
        words["member_mtls"] = vouching
    return words


async def keep_copy(db: AsyncSession, actor: cs.Actor, head: Dict[str, Any], host_origin: str, room_id: str,
                    address: str) -> Dict[str, Any]:
    """RESIDENT side, after the host answered a join: the copy of the room and the joiner's seat in it, as the host said."""
    from agentvault_registry.services import chat_federation as fed
    host = str(head.get("host_registry") or host_origin).rstrip("/")
    conv = (await db.execute(select(Conversation).where(
        Conversation.host_registry == host, Conversation.remote_ref == room_id))).scalars().first()
    if conv is None:
        # V0682 82-DP: the host's first delivery may be making the copy at this moment (it sends one as soon as it seats us);
        # ensure_copy waits for it and takes its copy rather than make a second one
        conv, _ = await fed.ensure_copy(db, host, room_id, kind="room", title=head.get("title"), topic=head.get("topic"),
                                        join_rule=head.get("join_rule"), created_by_ptype="remote",
                                        created_by_id=str(head.get("address") or address))
    if "agent_mtls_required" in head:                     # Batch B P4: a copy follows its host's rule, a re-join included
        conv.agent_mtls_required = bool(head.get("agent_mtls_required"))
    if "files_stay_on_host" in head:                      # V0674 74-AT: a copy never fetches a file of a room that keeps its files on its host
        conv.files_stay_on_host = bool(head.get("files_stay_on_host"))
    if "no_secrets" in head:                              # V0678 77-L7: a copy shows its host's rule (the host judges)
        conv.no_secrets = bool(head.get("no_secrets"))
    state = str(head.get("state") or "pending")
    row = await cs._my_row(db, conv.id, actor)
    if row is None:
        db.add(ConversationParticipant(
            conversation_id=conv.id, ptype=actor.ptype,
            developer_id=actor.developer_id if actor.ptype == "developer" else None,
            agent_did=actor.agent_did if actor.ptype == "agent" else None, role="member", state=state))
    else:
        row.role, row.veiled, row.state = "member", False, state     # V0690 90-RM: their own join, whatever an invitation left here
    await db.commit()
    return {**head, "conversation_id": conv.id, "local": False}


async def _owner_of(db: AsyncSession, conv: Conversation) -> Tuple[ConversationParticipant, cs.Actor]:
    row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.role == "owner"))).scalars().first()
    if row is None:
        raise cs.ChatError(409, "this room has no owner")
    actor = cs.Actor(row.ptype, developer_id=row.developer_id, agent_did=row.agent_did, display_name="the room")
    return row, actor


async def _name_of_key(db: AsyncSession, key: Optional[str]) -> Optional[str]:
    """Batch B P2: a member's name for a room's action row (dev:<id>, agt:<did> or a remote address), never its key when a
    name is known."""
    k = str(key or "")
    if not k:
        return None
    # a remote member's address carries its registry (id@https://...), and its id may itself read dev:N
    pk = k if k.startswith("rem:") else (f"rem:{k}" if "@" in k else k)
    if pk.startswith("agt:"):
        pk = pk.lower()
    return (await cs.display_names(db, [pk])).get(pk) or k


def _head(conv: Conversation, row: ConversationParticipant) -> Dict[str, Any]:
    from agentvault_registry.services import chat_federation as fed
    # host_registry: the host's own base URL, the exact string its deliveries carry, so a resident keys its mirror by
    # the same value the deliveries look it up with
    # conversation_id (Batch B P2, R4): the thread a local join opens; the console opened /ourchat/undefined without it
    # ("this conversation could not be opened" after a join that went through). A resident's join overrides it with its mirror's.
    return {"room_ref": conv.id, "conversation_id": conv.id, "address": room_address(conv),
            "host_registry": fed.self_base_url().rstrip("/"),
            "title": conv.title, "topic": conv.topic,
            # V0670 70-C7: one pending state: a seat that waits posts nothing
            "join_rule": conv.join_rule, "state": row.state, "can_post": bool(row.can_post) and row.state == "active",
            "agent_mtls_required": bool(getattr(conv, "agent_mtls_required", False)),
            "files_stay_on_host": bool(getattr(conv, "files_stay_on_host", False)),     # V0674 74-AT
            "no_secrets": bool(getattr(conv, "no_secrets", False)),     # V0678 77-L7
            "last_seq": int(conv.last_seq or 0)}


# ── moderation (the host only) ────────────────────────────────────────────────────────────────────────────────────
async def room_action(db: AsyncSession, conversation_id: str, actor: cs.Actor, action: str,
                      target_key: Optional[str] = None, value: Optional[str] = None) -> Dict[str, Any]:
    """One operator act in a room this registry hosts, by its owner or a moderator, on a member of lower rank. Every act
    is a system row each member's copy shows."""
    if action not in ROOM_ACTIONS:
        raise cs.ChatError(422, f"unknown room action {action!r}")
    if target_key and "@" in target_key:
        from agentvault_registry.services import chat_federation as fed
        target_key = fed.canonical_remote_key(target_key)   # V0670 70-C12: one form for a remote member
    conv = await _hosted_room(db, conversation_id)
    if action in LOCKED_ACTIONS:
        await _lock_room(db, conv)
    my_row = await cs._my_row(db, conv.id, actor)
    if action == "invite":
        if not may_invite(conv, my_row):
            raise cs.ChatError(403, "in this room only the owner and moderators invite")
        await cs.require_room_mtls(db, conv, actor)
    elif action in OFFER_ANSWERS:
        if my_row is None or my_row.state != "active":
            raise cs.ChatError(403, "only a member of this room answers an offer of it")
    elif my_row is None or my_row.state != "active" or my_row.role not in OPERATOR_ROLES:
        raise cs.ChatError(403, "room operations need the room's owner or a moderator")
    target: Optional[ConversationParticipant] = None
    target_name: Optional[str] = None
    stop_waiting = False                 # V0670 70-C11: the stopped seat was never let in (a request refused)
    was_state: Optional[str] = None
    was_veiled = False                   # V0690 90-RM: a seat its member never saw: no line is theirs to read
    if action == "invite":
        target = await _invite(db, conv, actor, target_key)
        target_name = await _name_of_key(db, target_key)
    elif action in ("mute", "unmute", "remove", "ban", "accept", "decline", "moderator", "unmoderator"):
        if not target_key:
            raise cs.ChatError(422, f"{action} needs a member")
        rows = (await db.execute(select(ConversationParticipant).where(
            ConversationParticipant.conversation_id == conv.id))).scalars().all()
        target = next((p for p in rows if _key_of_row(p) == target_key), None)
        if target is not None and target.ptype == "remote" and target.remote_key != target_key:
            target.remote_key = target_key        # V0670 70-C12: a seat found under an older form takes the one form
        if target is None and action != "ban":
            raise cs.ChatError(404, "that member is not in this room")
        if target is not None:
            was_veiled = bool(target.veiled)
            was_state = "pending" if was_veiled else target.state
            if target.veiled and action == "accept":
                raise cs.ChatError(409, "that member was invited: its own join seats it")
            if target.veiled and action == "decline":
                raise cs.ChatError(409, "that member was invited: remove the invitation instead")
            if target.id == my_row.id:
                raise cs.ChatError(422, "you cannot act on yourself")
            if target.role == "owner" or (target.role == "moderator" and my_row.role != "owner"):
                raise cs.ChatError(403, "an operator acts only on a member of lower rank")
        if action in ("moderator", "unmoderator") and my_row.role != "owner":
            raise cs.ChatError(403, "only the room's owner names its moderators")
        target_name = await _name_of_key(db, target_key)
    if action == "invite":
        pass                                  # seated pending by _invite; the invitee's own join accepts it
    elif action == "mute":
        target.can_post = False
    elif action == "unmute":
        target.can_post = True
    elif action == "accept":
        if target.state != "pending":
            raise cs.ChatError(409, "that member is not asking to join")
        if target.role == "invited":
            # an invitation waits for the invitee: its own join seats it (and, in a room that asks agents for mTLS, carries
            # its registry's word for its identity), never an operator's accept on its behalf
            raise cs.ChatError(409, "that member was invited: its own join seats it")
        if target.ptype == "remote":
            # V0673 73-P5b: the pack may have tightened since the request was made, so the accept asks data_residency again (the request stays pending when it refuses)
            from agentvault_registry.services import chat_federation as _fed
            _home = _fed.parse_remote_key(target.remote_key or target_key or "")
            if _home:
                await _residency(db, conv, _home[1], "room accept", str(actor.sender_id))
        target.state, target.role = "active", "member"
    elif action == "decline":
        # V0670 70-C7: an operator refuses a request to join; the joiner may ask again (a ban is the lasting answer)
        if target.state != "pending":
            raise cs.ChatError(409, "that member is not asking to join")
        if target.role == "invited":
            raise cs.ChatError(409, "that member was invited: remove the invitation instead")
        stop_waiting = True
        target.state, target.role = "left", "member"
    elif action in ("remove", "ban"):
        if target is not None:
            if conv.offered_owner_key == _key_of_row(target):
                clear_offer(conv)
            target.veiled = False            # V0690 90-RM: a seat that was only invited keeps that role: it was never taken
            stop_waiting = was_state == "pending"
            target.state, target.can_post, target.parked_role = "left", True, None
        if action == "ban" and not await _banned(db, conv.id, target_key):
            db.add(ChatRoomBan(conversation_id=conv.id, participant_key=target_key, banned_by=actor.key))
    elif action == "moderator":
        if target.veiled or target.state != "active":
            raise cs.ChatError(409, "only a member who is in the room is made a moderator")
        target.role = "moderator"
    elif action == "unmoderator":
        if target.role != "moderator":
            raise cs.ChatError(409, "that member is not a moderator")
        target.role = "member"
    elif action == "rule":
        if value not in JOIN_RULES:
            raise cs.ChatError(422, f"join_rule is one of {', '.join(JOIN_RULES)}")
        conv.join_rule = value
        if value == "invited":
            conv.listed = False                  # V0690 90-RM: a room by invitation is never listed
    elif action == "invite_rule":
        if my_row.role != "owner":
            raise cs.ChatError(403, "only the room's owner says who may invite")
        if value not in ("operators", "members"):
            raise cs.ChatError(422, "who may invite is operators or members")
        conv.who_may_invite = value
    elif action == "listed":
        if my_row.role != "owner":
            raise cs.ChatError(403, "only the room's owner lists it in the search")
        if value not in ("on", "off"):
            raise cs.ChatError(422, "listed is on or off")
        if value == "on" and (conv.join_rule or DEFAULT_JOIN_RULE) == "invited":
            raise cs.ChatError(409, "a room by invitation is never listed: let people ask to join first, or let anyone join")
        conv.listed = value == "on"
    elif action == "offer_owner":
        if my_row.role != "owner":
            raise cs.ChatError(403, "only the room's owner offers it to somebody")
        if conv.archived_at is not None:
            raise cs.ChatError(409, "this room is archived")
        if not target_key:
            raise cs.ChatError(422, "offer_owner needs a member")
        rows = (await db.execute(select(ConversationParticipant).where(
            ConversationParticipant.conversation_id == conv.id, ConversationParticipant.state == "active",
            ConversationParticipant.ptype.in_(("developer", "agent"))))).scalars().all()
        target = next((p for p in rows if _key_of_row(p) == target_key.lower() or _key_of_row(p) == target_key), None)
        if target is None:
            raise cs.ChatError(404, "that member is not in this room: a room is offered to a member of this registry who is in it")
        if target.id == my_row.id:
            raise cs.ChatError(422, "you own this room already")
        whom = cs.Actor(target.ptype, developer_id=target.developer_id, agent_did=target.agent_did, display_name="")
        if not await _may_own_in_its_organization(db, conv, whom):
            raise cs.ChatError(409, "this room belongs to an organization that member may not name, so it cannot pass to "
                                    "them; take the organization off the room first")
        conv.offered_owner_key, conv.offered_at = _key_of_row(target), _now()
        target_name = await _name_of_key(db, conv.offered_owner_key)
    elif action == "withdraw_offer":
        if my_row.role != "owner":
            raise cs.ChatError(403, "only the room's owner takes its offer back")
        if not offer_live(conv):
            raise cs.ChatError(409, "this room is not offered to anybody")
        clear_offer(conv)
    elif action in OFFER_ANSWERS:
        if not offer_live(conv):
            raise cs.ChatError(409, "this room is not offered to anybody (an offer ends after 7 days, or when it is taken back)")
        if conv.offered_owner_key != actor.key:
            raise cs.ChatError(403, "this room is not offered to you")
        if action == "take_offer":
            if not await _may_own_in_its_organization(db, conv, actor):
                raise cs.ChatError(409, "this room belongs to an organization you may not name, so you cannot take it over; "
                                        "its owner can take the organization off the room first")
            await _lock_principal(db, actor.ptype, actor.sender_id)
            owned = await open_rooms_owned(db, actor.ptype, str(actor.sender_id))
            if owned >= MAX_ROOMS_PER_OWNER:
                raise cs.ChatError(409, f"you own {owned} open rooms here, the most one owner may ({MAX_ROOMS_PER_OWNER}); "
                                        "archive one first")
            old, _old_actor = await _owner_of(db, conv)
            old.role = "moderator"
            my_row.role, my_row.can_post = "owner", True
        clear_offer(conv)
    elif action == "mtls":
        held_seats = await _set_agent_mtls(db, conv, actor, my_row, value)      # V0672 72-CF3: the seats the rule held, named on the line
    elif action == "files":
        _set_files(conv, my_row, value)                                         # V0674 74-AT
    elif action == "set_logo":
        raise cs.ChatError(422, f"a room's logo is uploaded: PUT /api/v1/chat/rooms/{conv.id}/logo with a PNG or a JPEG")
    elif action == "clear_logo":
        await _clear_logo(db, conv, my_row)
    elif action == "set_org":
        target_name = await _set_org(db, conv, actor, my_row, value)
    elif action == "clear_org":
        target_name = await _clear_org(db, conv, my_row)
    elif action == "topic":
        conv.topic = (value or "").strip()[:200] or None
    elif action == "title":
        t = (value or "").strip()
        if not t or len(t) > TITLE_MAX:
            raise cs.ChatError(422, f"a room needs a title of 1 to {TITLE_MAX} characters")
        conv.title = t
    elif action == "archive":
        if conv.archived_at is not None:
            raise cs.ChatError(409, "this room is already archived")
        conv.archived_at, conv.archived_by = _now(), actor.key
        clear_offer(conv)
        await _publish_room(db, conv, "archive")
    elif action == "unarchive":
        if conv.archived_at is None:
            raise cs.ChatError(409, "this room is not archived")
        holder = (await db.execute(select(ConversationParticipant).where(
            ConversationParticipant.conversation_id == conv.id, ConversationParticipant.role == "owner"))).scalars().first()
        if holder is not None:                       # a room without an owner's seat counts against nobody
            who = holder.developer_id if holder.ptype == "developer" else holder.agent_did
            await _lock_principal(db, holder.ptype, who)
            if await open_rooms_owned(db, holder.ptype, str(who)) >= MAX_ROOMS_PER_OWNER:
                raise cs.ChatError(409, f"its owner already has {MAX_ROOMS_PER_OWNER} open rooms here, the most one owner may; "
                                        "archive another first")
        conv.archived_at, conv.archived_by = None, None
        await _publish_room(db, conv, "unarchive")
    # V0670 70-C7: an act on a member names it on the line (its key), and an act that decides a remote seat's fate reaches
    # that seat's home even when the seat is not (or no longer) active: its outcome, and nothing else of the room
    outcome = (target.remote_key if action in OUTCOME_ACTIONS and target is not None and target.ptype == "remote"
               else None)
    # V0670 70-C11: a seat this act stops reads the room up to this act's line (a seat already gone keeps its own stop)
    stops = (target if action in ("remove", "ban", "decline") and target is not None and was_state != "left" and not was_veiled
             else None)
    msg = await _post_system(db, conv, actor, my_row, action, target_name, value,
                             target_key=target_key if target is not None else None, outcome_for=outcome,
                             stop_seat=stops, stop_waiting=stop_waiting,
                             extra=({"held": held_seats[:20]} if action == "mtls" and held_seats else None))
    # V0690 90-RM: whom an invitation or an offer is for hears of it (a resident of another registry hears it from its own,
    # with the delivery of this line); never somebody whose seat is veiled
    if action in ("invite", "offer_owner") and target is not None and target.ptype in ("developer", "agent") and not target.veiled:
        cs.spawn(cs.notify_room_invitation(
            conv.id, conv.title, str((msg.card or {}).get("by_name") or ""), developer_id=target.developer_id,
            agent_did=target.agent_did, line=cs.serialize_message(msg), offer=action == "offer_owner"))
    return {"ok": True, "action": action, "seq": int(msg.seq), "system_message": cs.serialize_message(msg),
            # a veiled seat answers as any invitation that waits
            "target": target_key, "target_state": "pending" if getattr(target, "veiled", False) else getattr(target, "state", None),
            "target_can_post": getattr(target, "can_post", None), "join_rule": conv.join_rule,
            "archived": conv.archived_at is not None,
            "agent_mtls_required": bool(getattr(conv, "agent_mtls_required", False)),
            "files_stay_on_host": bool(getattr(conv, "files_stay_on_host", False)),
            "no_secrets": bool(getattr(conv, "no_secrets", False)),     # V0678 77-L7
            "org_id": conv.org_id}


ORG_OWNER_ONLY = "only the room's owner names the organization that owns it"

# ── V0670 70-C6: a room's own logo, hosted like an organization's ───────────────────────────────────────────────────
# The bytes live on the registry that hosts the room and are served from its own origin (GET /api/v1/chat/rooms/{id}/logo),
# as an organization's logo is (V0657: a logo address on another host is never shown, so no viewer's browser calls a third
# party). A room without one shows its organization's, if an organization owns it. A copy keeps the address its host states
# (conversations.logo_url) and shows that.
LOGO_OWNER_ONLY = "only the room's owner sets its logo"
LOGO_MAX_BYTES = 256 * 1024
LOGO_TYPES = {"png": "image/png", "jpeg": "image/jpeg"}


def room_logo_path(conversation_id: str, sha256: Optional[str]) -> Optional[str]:
    """Where this registry serves a room's own logo (relative to its own origin), versioned by its bytes."""
    if not conversation_id or not sha256:
        return None
    return f"/api/v1/chat/rooms/{conversation_id}/logo?v={sha256[:12]}"


async def room_logos(db: AsyncSession, convs: List[Conversation]) -> Dict[str, Optional[str]]:
    """The logo each room shows, by its id, in a few statements for a page of rooms: a hosted room's own (a path on this
    registry), else its organization's hosted logo, else None; a copy the address its host stated. A read that fails
    answers what it has (a list never fails over a logo)."""
    out: Dict[str, Optional[str]] = {}
    hosted = [c for c in convs if c.kind == "room" and not getattr(c, "host_registry", None)]
    for c in convs:
        if c.kind == "room" and getattr(c, "host_registry", None):
            out[str(c.id)] = getattr(c, "logo_url", None) or None
    if not hosted:
        return out
    try:
        own = {str(r[0]): r[1] for r in (await db.execute(
            select(ChatRoomLogo.conversation_id, ChatRoomLogo.sha256).where(
                ChatRoomLogo.conversation_id.in_([str(c.id) for c in hosted])))).all()}
        need_org = [str(c.org_id) for c in hosted if str(c.id) not in own and getattr(c, "org_id", None)]
        orgs: Dict[str, Dict[str, Any]] = {}
        if need_org:
            from agentvault_registry.services import org_mark as _om
            orgs = await _om.room_orgs(db, need_org)
        for c in hosted:
            cid = str(c.id)
            out[cid] = room_logo_path(cid, own[cid]) if cid in own else (
                (orgs.get(str(c.org_id)) or {}).get("logo") if getattr(c, "org_id", None) else None)
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHATROOM] the rooms' logos could not be read: %s", e)
    return out


async def room_logo(db: AsyncSession, conv: Conversation) -> Optional[str]:
    """The logo this room shows (room_logos for one room)."""
    return (await room_logos(db, [conv])).get(str(conv.id))


async def stated_logo(db: AsyncSession, conv: Conversation) -> Optional[str]:
    """The logo a host states to its room's copies: the one it shows, as an address on its own public origin (the base its
    deliveries name), so a copy's members load it from the room's host and from nobody else."""
    path = await room_logo(db, conv)
    if not path:
        return None
    from agentvault_registry.services import chat_federation as fed
    base = fed.self_base_url().rstrip("/")
    return f"{base}{path}" if base and path.startswith("/") else None


async def set_room_logo(db: AsyncSession, conversation_id: str, actor: cs.Actor, raw: bytes) -> Dict[str, Any]:
    """The owner uploads the room's logo, on the host: a PNG or a JPEG, at most LOGO_MAX_BYTES, the type read from the
    bytes (SVG is refused: it can carry script). It replaces any earlier one, and one room line says so; every copy shows it
    from its next delivery (this line's)."""
    import hashlib
    from agentvault_registry.core.image_sniff import sniff_image_format
    conv = await _hosted_room(db, conversation_id)
    my_row = await cs._my_row(db, conv.id, actor)
    if my_row is None or my_row.state != "active" or my_row.role != "owner":
        raise cs.ChatError(403, LOGO_OWNER_ONLY)
    if getattr(conv, "archived_at", None) is not None:
        raise cs.ChatError(409, "this room is archived: its logo stays as it is")
    if len(raw or b"") > LOGO_MAX_BYTES:
        raise cs.ChatError(413, f"a room's logo is at most {LOGO_MAX_BYTES // 1024} KB")
    fmt = sniff_image_format(raw[:64]) if raw else None
    if fmt not in LOGO_TYPES:
        raise cs.ChatError(415, f"a room's logo is a PNG or a JPEG (this file reads as {fmt or 'neither'})")
    digest = hashlib.sha256(raw).hexdigest()
    row = (await db.execute(select(ChatRoomLogo).where(ChatRoomLogo.conversation_id == conv.id))).scalar_one_or_none()
    if row is None:
        db.add(ChatRoomLogo(conversation_id=conv.id, content_type=LOGO_TYPES[fmt], data=raw, sha256=digest, size=len(raw)))
    else:
        row.content_type, row.data, row.sha256, row.size = LOGO_TYPES[fmt], raw, digest, len(raw)
    await db.flush()
    msg = await _post_system(db, conv, actor, my_row, "set_logo", None, None)
    return {"ok": True, "conversation_id": conv.id, "logo": room_logo_path(conv.id, digest), "size": len(raw),
            "content_type": LOGO_TYPES[fmt], "seq": int(msg.seq), "system_message": cs.serialize_message(msg)}


async def _clear_logo(db: AsyncSession, conv: Conversation, my_row: ConversationParticipant) -> None:
    if my_row.role != "owner":
        raise cs.ChatError(403, LOGO_OWNER_ONLY)
    row = (await db.execute(select(ChatRoomLogo).where(ChatRoomLogo.conversation_id == conv.id))).scalar_one_or_none()
    if row is None:
        raise cs.ChatError(409, "this room has no logo of its own")
    await db.delete(row)
    await db.flush()


async def logo_bytes(db: AsyncSession, conversation_id: str) -> Optional[Tuple[bytes, str, str]]:
    """(bytes, content type, sha256) of a room's own logo hosted here, else None."""
    row = (await db.execute(select(ChatRoomLogo).where(ChatRoomLogo.conversation_id == str(conversation_id)))).scalar_one_or_none()
    return (bytes(row.data), row.content_type, row.sha256) if row is not None else None


async def orgs_owner_may_name(db: AsyncSession, actor: cs.Actor) -> List[Dict[str, str]]:
    """V0670 70-C1 (design B0b): the organizations this principal may name as the one that owns a room it owns: an agent its
    own organization, a developer one it owns or administers. Active organizations only, by name."""
    if actor.ptype == "agent" and actor.agent_did:
        oid = await cs._agent_org_id(db, actor.agent_did)
        ids = [str(oid)] if oid else []
    elif actor.ptype == "developer" and actor.developer_id is not None:
        me = int(actor.developer_id)
        ids = [str(r[0]) for r in (await db.execute(text(
            "SELECT id FROM organizations WHERE owner_id = :me UNION SELECT organization_id FROM organization_members "
            "WHERE developer_id = :me AND is_active = true AND role IN ('owner', 'admin')"), {"me": me})).all()]
    else:
        ids = []
    if not ids:
        return []
    rows = (await db.execute(text("SELECT id, name FROM organizations WHERE id IN :ids AND is_active = true ORDER BY name")
                             .bindparams(bindparam("ids", expanding=True)), {"ids": ids})).all()
    return [{"id": str(r[0]), "name": str(r[1] or "")} for r in rows]


async def _may_own_in_its_organization(db: AsyncSession, conv: Conversation, whom: cs.Actor) -> bool:
    """V0690 90-RM: a room keeps the organization it belongs to when it changes hands, so it passes only to somebody who
    could have named that organization themselves."""
    return not conv.org_id or str(conv.org_id) in {o["id"] for o in await orgs_owner_may_name(db, whom)}


async def _set_org(db: AsyncSession, conv: Conversation, actor: cs.Actor, my_row: ConversationParticipant,
                   value: Optional[str]) -> str:
    """V0670 70-C1 (design B0b R6-a): the room's owner names the organization that owns the room: its own organization only
    (an agent: the one it is assigned to; a developer: one it owns or administers). The approval cards and the status board
    then live in the room with that organization's own deciders, approvers and editors; the room stays a room (its join
    rule, members, listing and copies on other registries are unchanged). Returns the organization's name for the row."""
    if my_row.role != "owner":
        raise cs.ChatError(403, ORG_OWNER_ONLY)
    oid = (value or "").strip()
    if not oid:
        raise cs.ChatError(422, "set_org names the organization by its id")
    org = (await db.execute(text("SELECT id, name FROM organizations WHERE id = :o AND is_active = true"),
                            {"o": oid})).first()
    if org is None or oid not in {o["id"] for o in await orgs_owner_may_name(db, actor)}:
        raise cs.ChatError(403, "you can name only your own organization")
    if str(conv.org_id or "") == oid:
        raise cs.ChatError(409, "this room already belongs to that organization")
    conv.org_id = oid
    return str(org[1] or oid)


async def _clear_org(db: AsyncSession, conv: Conversation, my_row: ConversationParticipant) -> str:
    """V0670 70-C1: the room's owner says the room belongs to no organization: its approvals and board refuse again (their
    records stay; an undecided request expires as any does). Returns the organization's name for the row."""
    if my_row.role != "owner":
        raise cs.ChatError(403, ORG_OWNER_ONLY)
    if not conv.org_id:
        raise cs.ChatError(409, "this room belongs to no organization")
    row = (await db.execute(text("SELECT name FROM organizations WHERE id = :o"), {"o": conv.org_id})).first()
    conv.org_id = None
    return str(row[0]) if row is not None and row[0] else "its organization"


def _set_files(conv: Conversation, my_row: ConversationParticipant, value: Optional[str]) -> None:
    """V0674 74-AT: the room's owner keeps its files on its host (`host`: the copies never fetch them, and the host refuses a copy that asks)
    or lets the copies fetch a file when one of their members opens it (`copies`, the default). The setting rides every delivery and join head,
    so each copy says so and does not ask."""
    if my_row.role != "owner":
        raise cs.ChatError(403, "only the room's owner decides where its files are kept")
    if value not in ("host", "copies"):
        raise cs.ChatError(422, "files is host or copies")
    want = value == "host"
    if want == bool(getattr(conv, "files_stay_on_host", False)):
        raise cs.ChatError(409, "this room already keeps its files on its host" if want else "the copies of this room already fetch its files")
    conv.files_stay_on_host = want


async def _set_agent_mtls(db: AsyncSession, conv: Conversation, actor: cs.Actor, my_row: ConversationParticipant,
                          value: Optional[str]) -> List[str]:
    """Batch B P4: the room's owner asks every agent here for an active mTLS identity (`on`) or stops asking (`off`).
    Turning it on: the owner's own agent first (a rule its owner does not meet would lock the owner out of its own room),
    and every remote AGENT seat is held for its home's word (pending, invited, its role kept in parked_role): its home's
    next join carries that word and seats it again in its role (seat_remote), and until then the seat neither posts nor
    receives. Turning it off gives every seat still held back its role, so stopping asking is the one act that undoes
    asking. People are not asked.
    V0672 72-CF3: turning it ON asks each remote agent's HOME for its word of this moment first (the host asks, over the federation channel, as it does
    before admitting a post): a seat whose home vouches for it keeps its seat and its role with no rejoin; one whose home does not vouch, or cannot be asked, is
    held as before, and the held seats are returned so the act's line can name them. A seat is never kept on this registry's copy of a card alone."""
    if my_row.role != "owner":
        raise cs.ChatError(403, "only the room's owner sets what its agents need")
    if value not in ("on", "off"):
        raise cs.ChatError(422, "mtls is on or off")
    want = value == "on"
    if want == bool(getattr(conv, "agent_mtls_required", False)):
        raise cs.ChatError(409, "this room already asks every agent for an active mTLS identity" if want
                           else "this room does not ask its agents for an mTLS identity")
    if want and not cs.room_mtls_rule_allowed():
        raise cs.ChatError(409, "agent mTLS rooms are switched off on this registry")
    if want and actor.ptype == "agent":
        active, revoked_at = (await cs.agent_mtls_states(db, [actor.agent_did or ""])).get((actor.agent_did or "").lower(), (False, None))
        if not active:
            raise cs.ChatError(409, f"turn it on once your own agent meets it: {cs.mtls_refusal(revoked_at)}")
    conv.agent_mtls_required = want
    held: List[str] = []
    if want:
        from agentvault_registry.services import chat_federation as fed
        rows = (await db.execute(select(ConversationParticipant).where(
            ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "remote",
            ConversationParticipant.state == "active"))).scalars().all()
        seats: List[Tuple[ConversationParticipant, str, str]] = []
        for p in rows:
            parsed = fed.parse_remote_key(p.remote_key or "")
            if parsed and _is_agent_key(parsed[0]):
                seats.append((p, parsed[0], parsed[1]))
        words: Dict[str, Optional[Tuple[bool, Optional[str]]]] = {}
        by_home: Dict[str, List[str]] = {}
        for _p, did, home in seats:
            by_home.setdefault(home, []).append(did)
        for home, dids in by_home.items():
            got = await fed.ask_home_word(db, home, dids, fresh=True)
            for d in dids:
                words[d.lower()] = None if got is None else got.get(d.lower())
        for p, did, _home in seats:
            if vouch_verdict(None, words.get(did.lower())) == VOUCHED:
                continue                                    # its home vouches for it now: the seat stays, in its role
            hold_seat(p)
            held.append((p.display_name or "").strip() or did)
    else:
        rows = (await db.execute(select(ConversationParticipant).where(
            ConversationParticipant.conversation_id == conv.id,
            ConversationParticipant.parked_role.is_not(None)))).scalars().all()
        for p in rows:
            if p.state == "pending" and p.role == "invited":
                p.state, p.role = "active", p.parked_role
            p.parked_role = None
    return held


async def listed_rooms(db: AsyncSession, q: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
    """V0690 90-RM: the rooms of this registry whose owner lists them: name, topic, owner, how many are in it and how one
    joins. Never a line, never a member's name but the owner's; a room by invitation or an archived one is never here."""
    stmt = select(Conversation).where(
        Conversation.kind == "room", Conversation.host_registry.is_(None), Conversation.archived_at.is_(None),
        Conversation.listed.is_(True), Conversation.join_rule.in_(("request", "anyone")))
    word = (q or "").strip()
    if word:
        like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(Conversation.title.ilike(like, escape="\\") | Conversation.topic.ilike(like, escape="\\"))
    convs = (await db.execute(stmt.order_by(Conversation.last_message_at.desc().nulls_last(), Conversation.id)
                              .limit(max(1, min(int(limit), 50))))).scalars().all()
    if not convs:
        return []
    ids = [c.id for c in convs]
    P = ConversationParticipant
    counts = dict((await db.execute(select(P.conversation_id, func.count()).where(
        P.conversation_id.in_(ids), P.state == "active").group_by(P.conversation_id))).all())
    owners = (await db.execute(select(P).where(P.conversation_id.in_(ids), P.role == "owner"))).scalars().all()
    names = await cs.display_names(db, [cs.part_key(p) for p in owners]) if owners else {}
    owner_of = {p.conversation_id: names.get(cs.part_key(p)) for p in owners}
    return [{"conversation_id": c.id, "address": room_address(c), "title": c.title, "topic": c.topic,
             "owner": owner_of.get(c.id), "members": int(counts.get(c.id, 0)), "join_rule": c.join_rule} for c in convs]


async def _publish_room(db: AsyncSession, conv: Conversation, action: str) -> None:
    """V0663: tell the registries that have a member in this room (services/chat_fed_events): they follow an archive, an
    unarchive and a close. Queued in the act's own transaction."""
    from agentvault_registry.services import chat_fed_events as fev
    await fev.publish(db, conv, {"type": "room", "action": action, "at": _now().isoformat()})


async def close_room(db: AsyncSession, conversation_id: str, actor: cs.Actor) -> Dict[str, Any]:
    """Close a room nobody has spoken in: the room, its seats and its system rows are removed. By its owner or a moderator,
    on a room this registry hosts. A room with any message from a person or an agent is archived instead (archive keeps the
    history; close would destroy it). The copies on other registries are not reached: they keep a mirror of an empty room."""
    from agentvault_registry.models import ChatMessage
    conv = await _hosted_room(db, conversation_id)
    my_row = await cs._my_row(db, conv.id, actor)
    if my_row is None or my_row.state != "active" or my_row.role not in OPERATOR_ROLES:
        raise cs.ChatError(403, "closing a room needs the room's owner or a moderator")
    spoken = int((await db.execute(select(func.count()).select_from(ChatMessage).where(
        ChatMessage.conversation_id == conv.id, ChatMessage.kind != "system"))).scalar() or 0)
    if spoken:
        raise cs.ChatError(409, "this room has messages: archive it instead, which keeps its history")
    await _publish_room(db, conv, "close")           # the registries that mirror it drop the empty room too
    await db.delete(conv)
    await db.commit()
    return {"ok": True, "closed": conversation_id}


async def _invite(db: AsyncSession, conv: Conversation, actor: cs.Actor, key: Optional[str]) -> ConversationParticipant:
    """Seat an invitee PENDING with role 'invited': a remote address (its home learns it with the next delivery and
    shows it in its Requests lane; its accept is its own registry's join) or a local principal (dev:<id>, agt:<did>).
    V0690 90-RM: an invitation is a first contact and obeys the invited person's own rules (chat_service.first_contact);
    from somebody they block it is seated veiled, which they never see, and the inviter reads the same answer."""
    from agentvault_registry.services import chat_federation as fed
    shape = "invite needs a member: dev:<id>, agt:<did> or id@https://their.registry"
    if not key:
        raise cs.ChatError(422, shape)
    ptype, pid, arow = None, None, None
    if "@" in key:
        key = fed.canonical_remote_key(key)   # V0670 70-C12: agt:did:x@https://peer and did:x@https://peer are one agent
    elif key.startswith("dev:") and key[4:].isdigit():
        ptype, pid = "developer", int(key[4:])
        if not await cs._developer_exists(db, pid):
            raise cs.ChatError(404, "there is no such person here")
        key = cs.principal_key(ptype, pid)
    elif key.startswith("agt:"):
        arow = await cs._agent_row(db, key[4:])
        if arow is None or str(arow[1] or "").lower() in ("revoked", "suspended"):
            raise cs.ChatError(404, "there is no such agent here: an agent of another registry is invited by its address")
        ptype, pid = "agent", str(arow[0])
        key = cs.principal_key(ptype, pid)
    else:
        raise cs.ChatError(422, shape)
    if await _banned(db, conv.id, key):
        raise cs.ChatError(403, "this room's operators removed that participant for good")
    rows = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id))).scalars().all()
    have = next((p for p in rows if _key_of_row(p) == key), None)
    if have is not None and (have.veiled or have.state in SEATED):
        raise cs.ChatError(409, f"that member is already {'pending' if have.veiled else have.state} here")
    if have is not None and have.role == "owner":
        # an invitation would rewrite the seat's role and leave the room without an owner
        raise cs.ChatError(409, "that member owns this room: the owner may come back at any time by joining")
    if have is None and await _seated_count(db, conv.id) >= MAX_MEMBERS:
        raise cs.ChatError(409, f"this room is full ({MAX_MEMBERS} members)")
    parsed = None
    if ptype is None:
        parsed = fed.parse_remote_key(key)
        if not parsed:
            raise cs.ChatError(422, shape)
        await fed.assert_peer_allowed(db, parsed[1])
        await _residency(db, conv, parsed[1], "room invite", str(actor.sender_id))   # V0673 73-P5: the organization's data_residency, at the invite
    target_key = cs.principal_key(ptype, pid) if ptype else cs.principal_key("remote", key)
    blocks = await cs.blocks_between(db, actor.key, target_key)
    if blocks["a_blocks_b"]:
        raise cs.ChatError(403, "you have blocked this person or agent: unblock to invite them")
    household = ptype is not None and await cs.same_household_of(db, actor, ptype, pid, arow)
    state, _receipt = await cs.first_contact(db, actor, ptype or "remote", pid if ptype else key, target_key,
                                             same_household=household, blocks=blocks, invitation=True)
    veiled = state == "left"
    seat_state = "left" if veiled else "pending"
    if have is not None:
        have.state, have.role, have.can_post, have.parked_role, have.veiled = seat_state, "invited", True, None, veiled
        if have.ptype == "remote":
            have.remote_key = key
        return have
    row = ConversationParticipant(conversation_id=conv.id, role="invited", state=seat_state, veiled=veiled)
    if ptype == "developer":
        row.ptype, row.developer_id = "developer", pid
    elif ptype == "agent":
        row.ptype, row.agent_did = "agent", pid
    else:
        row.ptype, row.remote_key = "remote", fed.remote_key(*parsed)
    if veiled:
        cs.mark_stopped(row, 0, True)            # it reads nothing, whatever asks
    db.add(row)
    await db.flush()
    return row


async def room_info(db: AsyncSession, actor: cs.Actor, conversation_id: str) -> Dict[str, Any]:
    """A room as its members see it: the head (address, rule, title, topic), your own seat, and its members with the
    key each goes by here, their role, state and whether they may post. On the host the list is the room's own; on a
    resident's copy it is what the host's deliveries said (a copy never moderates). Read by any seated member; an
    operator's list includes the pending requests."""
    conv = (await db.execute(select(Conversation).where(Conversation.id == conversation_id))).scalars().first()
    if conv is None or conv.kind != "room":
        raise cs.ChatError(404, "no such room here")
    me = await cs._my_row(db, conv.id, actor)
    if me is None or me.veiled:
        raise cs.ChatError(403, "you are not in this room")
    hosted = conv.host_registry is None
    operator = hosted and me.state == "active" and me.role in OPERATOR_ROLES
    rows = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id))).scalars().all()
    if cs.room_seat_stopped(conv, me):
        rows = []                        # V0670 70-C11: a seat that left reads no current member list (the side panel)
    # Batch B P2: every member by name, a remote one too (the name its home states, kept on its seat)
    keys = [cs.part_key(p) for p in rows]
    names = await cs.display_names(db, keys) if keys else {}
    # Batch B P4: in a room that asks for agent mTLS, each agent of this registry shows whether its identity is active
    mtls_on = cs.room_requires_agent_mtls(conv)
    states = await cs.agent_mtls_states(db, [p.agent_did for p in rows if p.ptype == "agent" and p.agent_did]) if mtls_on else {}
    # V0672 72-W2: what each member's row draws: its kind and id (the face every view draws), a person's handle here (the
    # profile and a mention), a remote member's home (its mark and the link to it there), and for an agent of this
    # registry assigned to the room's organization the presence the organization's room reads (live or away), shown to
    # a reader who may read that organization's presence anyway
    handles = await _handles(db, [p.developer_id for p in rows if p.ptype == "developer" and p.developer_id is not None])
    present = await _org_presence_for(db, conv, actor) if hosted and conv.org_id else {}
    from agentvault_registry.services import chat_federation as _fed
    # V0671 71-RM2: a hosted room's remote agents, each home asked once for all of its agents here (a short memory in fed.ask_home_word)
    from agentvault_registry.services import chat_federation as fed_for_head
    remote_words: Dict[str, Optional[Tuple[bool, Optional[str]]]] = {}
    if mtls_on and hosted:
        by_home: Dict[str, List[str]] = {}
        for p in rows:
            sk = fed_for_head.parse_remote_key(p.remote_key or "") if p.ptype == "remote" and p.state != "left" else None
            if sk and _is_agent_key(sk[0]):
                by_home.setdefault(sk[1], []).append(sk[0])
        for home, dids in by_home.items():
            got = await fed_for_head.ask_home_word(db, home, dids)
            for d in dids:
                remote_words[d.lower()] = None if got is None else got.get(d.lower())
    members = []
    for p in rows:
        # V0690 90-RM: a veiled seat shows to the room's operators as any invitation that waits
        seat_state, seat_role = ("pending", "invited") if p.veiled else (p.state, cs.role_read(p.state, p.role))
        if seat_state == "left" or (seat_state == "pending" and not operator and p.id != me.id):
            continue
        k = _key_of_row(p)
        m = {"key": k, "name": names.get(cs.part_key(p)) or names.get(k) or k, "remote": p.ptype == "remote",
             "role": seat_role,
             "state": seat_state, "can_post": bool(p.can_post), "ptype": p.ptype}
        if p.ptype == "developer":
            m["pid"], m["handle"] = int(p.developer_id), handles.get(int(p.developer_id))
        elif p.ptype == "agent":
            m["pid"] = p.agent_did
            seen = present.get(str(p.agent_did or "").lower())
            if seen is not None:
                m["presence"] = {"status": seen.get("status"), "last_active_at": seen.get("last_active_at")}
        else:
            parsed = _fed.parse_remote_key(k)
            m["pid"], m["home"] = k, (parsed[1] if parsed else None)
        if mtls_on and p.ptype == "agent":
            m["mtls"] = "active" if states.get((p.agent_did or "").lower(), (False, None))[0] else "lapsed"
        elif mtls_on and p.ptype == "remote" and hosted:
            # V0671 71-RM2: a remote agent's seat shows what its home says now (active, lapsed), or unknown when the home cannot be asked
            sk = fed_for_head.parse_remote_key(p.remote_key or "")
            if sk and _is_agent_key(sk[0]):
                w = remote_words.get(sk[0].lower())
                m["mtls"] = "unknown" if w is None else ("active" if w[0] and not w[1] else "lapsed")
        if p.ptype == "remote" and p.remote_identity:
            m["identity"] = p.remote_identity    # V0670 70-C9: the public identity its home states (the console draws its flare)
        if p.parked_role:
            m["held_for_mtls"] = True          # a remote agent the rule holds until its registry vouches for it
        members.append(m)
    head = {"room_ref": conv.remote_ref or conv.id, "conversation_id": conv.id, "title": conv.title,
            "topic": conv.topic, "join_rule": conv.join_rule, "hosted_here": hosted,
            "agent_mtls_required": mtls_on,
            "files_stay_on_host": bool(getattr(conv, "files_stay_on_host", False)),     # V0674 74-AT: the room says so on every copy
            "no_secrets": bool(getattr(conv, "no_secrets", False)),     # V0678 77-L7
            "archived": getattr(conv, "archived_at", None) is not None,
            "address": room_address(conv) if hosted else str(conv.created_by_id or ""),
            "host_registry": None if hosted else conv.host_registry}
    # V0670 70-C1 (design B0b): the organization that owns the room (its approvals and board), and for its owner the ones
    # it may name instead
    if hosted and conv.org_id:
        org_row = (await db.execute(text("SELECT name FROM organizations WHERE id = :o"), {"o": conv.org_id})).first()
        head["org"] = {"id": str(conv.org_id), "name": str(org_row[0]) if org_row is not None and org_row[0] else ""}
    else:
        head["org"] = None
    if hosted and me.state == "active" and me.role == "owner":
        head["org_choices"] = await orgs_owner_may_name(db, actor)
    # V0690 90-RM: who may invite and whether I may; whether the search shows the room; an open offer of it, told to its
    # owner and to the member it is offered to. A copy's members do none of these from here.
    head["who_may_invite"] = conv.who_may_invite if hosted else None
    head["can_invite"] = bool(hosted and may_invite(conv, me))
    head["listed"] = bool(hosted and conv.listed)
    head["offer"] = None
    if hosted and offer_live(conv):
        mine = conv.offered_owner_key == actor.key
        if mine or (me.state == "active" and me.role == "owner"):
            import datetime as _dt
            head["offer"] = {"key": conv.offered_owner_key, "name": await _name_of_key(db, conv.offered_owner_key), "mine": mine,
                             "until": (conv.offered_at + _dt.timedelta(days=OFFER_DAYS)).isoformat()}
    # V0671 71-RM3: the room's operators see a delivery to another registry that was refused for good and set aside (the line's seq, the peer, why):
    # what it would otherwise take the host's own outbox to show
    if hosted and operator:
        from agentvault_registry.models import ChatFederationOutbox as _O
        from agentvault_registry.services.chat_federation import REFUSED_FOR_GOOD
        dead = (await db.execute(select(_O.seq, _O.peer_base_url, _O.drop_reason, _O.dropped_at).where(
            _O.conversation_id == conv.id, _O.delivered_at.is_(None), _O.dropped_at.is_not(None), _O.dropped_by.is_(None),
            _O.drop_reason.like(REFUSED_FOR_GOOD + "%")).order_by(_O.seq).limit(10))).all()
        if dead:
            head["dead_deliveries"] = [{"seq": int(r[0]), "peer": r[1], "reason": str(r[2])[len(REFUSED_FOR_GOOD):][:300],
                                        "at": r[3].isoformat() if r[3] is not None else None} for r in dead]
    # V0670 70-C6: the logo the room shows (its own, else its organization's; a copy the one its host states), and on the
    # host whether it has one of its own (its owner's clear)
    head["logo"] = await room_logo(db, conv)
    head["own_logo"] = bool(hosted and await logo_bytes(db, conv.id) is not None)
    # V0675 (the room's settings in the console): what the rule says to an agent that fails it, for every seated member of a room this registry hosts
    # (one source: cs.mtls_refusal), and for the OWNER while the rule is off what turning it on would do: the agents of this registry here without an
    # active identity (named), and how many agents of other registries are seated (each one's home is asked when the rule goes on; the act's line names
    # the ones it holds). People are never asked and never listed.
    mtls_rule: Optional[Dict[str, Any]] = None
    if hosted:
        mtls_rule = {"refusal": cs.mtls_refusal(None)}
        if me.state == "active" and me.role == "owner" and not mtls_on:
            local = [p for p in rows if p.ptype == "agent" and p.state == "active" and p.agent_did]
            ok = await cs.agent_mtls_states(db, [p.agent_did for p in local])
            mtls_rule["would_hold"] = [names.get(cs.part_key(p)) or names.get(_key_of_row(p)) or _key_of_row(p)
                                       for p in local if not ok.get((p.agent_did or "").lower(), (False, None))[0]]
            mtls_rule["remote_agents"] = sum(1 for p in rows if p.ptype == "remote" and p.state == "active"
                                             and (lambda sk: bool(sk) and _is_agent_key(sk[0]))(_fed.parse_remote_key(p.remote_key or "")))
    return {**head, "my_state": me.state, "my_role": cs.role_read(me.state, me.role),
            "my_can_post": bool(me.can_post) and me.state == "active",       # V0670 70-C7: one pending state
            "i_moderate": operator, "members": members, "member_count": sum(1 for m in members if m["state"] == "active"),
            # Batch B P4: whether this registry lets a room's owner turn the agent mTLS rule on (stopping is always possible)
            "agent_mtls_allowed": bool(hosted and cs.room_mtls_rule_allowed()),
            "mtls_rule": mtls_rule}


async def word_for_host(db: AsyncSession, peer_identity: str, dids: List[str]) -> Dict[str, Any]:
    """V0671 71-RM2, HOME side: the mTLS word of this registry's own agents that hold a seat in a copy of a room hosted by the CALLING registry (enrolled, and
    when revoked). Nothing for any other agent: a registry learns about the agents it has seated, not about this one's agents at large."""
    from agentvault_registry.services import chat_federation as fed
    from agentvault_registry.models import Conversation as _C
    asked = sorted({str(d) for d in (dids or []) if d})[:100]
    if not asked:
        return {"agents": {}}
    rows = (await db.execute(select(ConversationParticipant.agent_did, _C.host_registry).join(
        _C, _C.id == ConversationParticipant.conversation_id).where(
        _C.kind == "room", _C.host_registry.is_not(None), ConversationParticipant.ptype == "agent",
        ConversationParticipant.agent_did.in_(asked + [d.lower() for d in asked])))).all()
    seated: set = set()
    for did, host in rows:
        if did and did.lower() not in seated and host and await fed.caller_is(db, peer_identity, host):
            seated.add(did.lower())
    states = await cs.agent_mtls_states(db, [d for d in asked if d.lower() in seated])
    return {"agents": {d: {"enrolled": bool(a), "revoked_at": r.isoformat() if r is not None else None} for d, (a, r) in states.items()}}


async def rule_for_peer(db: AsyncSession, room_ref: str, peer_identity: str) -> Dict[str, Any]:
    """V0671 71-RM1, HOST side: what a registry that has a member in this room asks before it refuses one of its own agents for the room's agent-mTLS
    rule: the rule as it stands NOW, and whether the room is archived. A copy learns the rule from a delivery or a join, and a thread's deliveries
    wait behind an earlier one that is backing off, so it could keep refusing, in the old sentence, for hours after the owner switched the rule off
    (L-O4's finding A). Only a registry with a seat in the room is answered (a seat of any state: an invited member asks too); to every other caller
    the room does not exist."""
    from agentvault_registry.services import chat_federation as fed
    conv = await _hosted_room(db, room_ref)
    seats = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "remote"))).scalars().all()
    for p in seats:
        parsed = fed.parse_remote_key(fed.canonical_remote_key(p.remote_key or ""))
        if parsed and await fed.caller_is(db, peer_identity, parsed[1]):
            return {"room_ref": conv.id, "agent_mtls_required": bool(getattr(conv, "agent_mtls_required", False)),
                    "files_stay_on_host": bool(getattr(conv, "files_stay_on_host", False)),
                    "no_secrets": bool(getattr(conv, "no_secrets", False)),     # V0678 77-L7
                    "archived": getattr(conv, "archived_at", None) is not None}
    raise cs.ChatError(404, "this registry does not host that room")


async def relay_gate(db: AsyncSession, conv: Conversation, part: ConversationParticipant, *, change: bool = False) -> None:
    """The host's checks before a remote member's relayed message takes a seq in a room: seated and active, not muted,
    not banned, and the room not archived (V0663 recut: an archived room takes nothing from another frame; `change` names a
    relayed edit, take-back, reaction or pin, which has its own sentence). (A dm keeps its own checks; this runs for rooms only.)"""
    if conv.kind != "room":
        return
    if await _banned(db, conv.id, str(part.remote_key or "")):
        raise cs.ChatError(403, "this room's operators removed you for good")
    if part.state == "pending":
        if getattr(part, "parked_role", None):
            raise cs.ChatError(403, "this room now needs agents with an active mTLS identity: join it again so your "
                                    "registry can vouch for yours")
        raise cs.ChatError(403, "your request to join this room is waiting for its operators")
    if part.state != "active":
        raise cs.ChatError(409, "you are no longer in this room")
    if not bool(part.can_post):
        raise cs.ChatError(403, "a room operator muted you here; you can read, not post")
    if getattr(conv, "archived_at", None) is not None:
        raise cs.ChatError(409, cs.ARCHIVED_CHANGE if change else cs.ARCHIVED_POST)
