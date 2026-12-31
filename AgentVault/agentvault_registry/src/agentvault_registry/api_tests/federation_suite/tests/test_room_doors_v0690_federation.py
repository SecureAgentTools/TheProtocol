"""Rooms other people can use (V0690 90-RM), met from outside by people of the flow's own on both sandbox registries (order
90-MV, point 1). Each rule is a named leg that fails at its own check.

room_doors_invitations       an invitation by name waits in the person's requests and seats nobody before their yes; it tells
                             them once; a declined one stays declined; invited again, they are told again; a person who takes
                             new threads from contacts only is not asked again, and is not invited by a stranger (a room that
                             anyone may join makes nobody a contact, a room both were seated in does); somebody who
                             blocks the inviter is told nothing and the inviter sees nothing of it; an invited agent's owner is
                             told once. Across the border: the invitation waits at the person's home and tells them once; a
                             second one waits for the first (the host is not told of a decline); the declined copy stays away
                             when the room speaks again.
room_doors_links_and_search  a link seats one person, once; a used, an unknown and a withdrawn link answer the same; a link
                             seats a person of the other registry; the search shows only the rooms their owner lists, and no
                             line of them; a line is changed by its writer only, a reaction counts once a person and comes
                             off, in a room only its owner (or a moderator) pins, and a line taken back leaves its tombstone.
                             The owner's own developer key (91-MT group 6) neither acts in the room, nor makes a link, nor
                             changes the owner's line: the room tool says so in its own words, and each reads as before.
room_doors_owners            a new owner says yes first, and the offered one is told once; a room of an organization is not
                             offered to somebody who may not name that organization, and is to an admin of it (the flow's
                             organization is removed at the end, a refusal a red leg); somebody who only waits is not made
                             a moderator, and a plain member is not unmoderated; a join leaves the owner's unread count alone;
                             the owner who left cannot be invited; while the owner is away others come in (here and from the
                             other registry) and each arrival writes its line; the owner comes back as the owner by joining and
                             by a link.
room_doors_erase             (90-ER, 90-MV point 4) a member may not erase another's line, and a card about units is erased
                             by nobody and reads as it was; an erased line keeps its place and author with a mark (who, when,
                             why), also the room's owner's erase of another's line; then no door finds its words: the thread,
                             the line's history (its earlier text too), searchChat and listChatPins here, and the copy and its
                             search on the other registry, whose state the host reads as "erased"; an answer to it stands and
                             points at the mark; a second erase is refused and changes nothing; the last line of the room of
                             the flow's own organization leaves listMyOrgRooms; and the tools' record holds the calls (the
                             tool, the room) without a word of the lines. Each door is first seen finding the word.

Every door goes through `_door`. DOOR is "tools" (90-MV point 1): a door one of V0690's room tools opens (90-RT: openChatRoom,
joinChatRoom, findChatRooms, actInChatRoom, chatRoomLinks, changeChatMessage) goes through that tool, signed in as the flow's
person, and each tool is named where it is called (`_tool_door`); the reads and the doors no room tool has stay on the route.
These doors exist on no sandbox before V0690: there the flows stop at their first leg with the door's own answer.

Writes: rooms on sandbox-A (archived at the end; a room has no delete), their lines and links, an agent and a webhook of the
flow's own, an organization of the flow's owner (deleted at the end, before the owner asks for its own deletion, which an open
organization would hold up), and the flow's own people on both registries (each asks for its own deletion at the end). No money
moves. The erase flow's organization room stays behind its deleted organization, empty after its one line was erased (an
organization's room has no archive act).
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.federation_suite import own_developer
from agentvault_registry.api_tests.federation_suite.decorator import federation_test
from agentvault_registry.api_tests.federation_suite.rig import AssertionResult, FederationTestRig, PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests.test_chat_g1_federation import (
    _A, _ADMIN, _B, _REQUIRES, _Legs, _agent, _call, _frames, _hook, _note_room, _origin, _rest, _run, _told, _until,
)
from agentvault_registry.api_tests.federation_suite.tests.test_chat_rooms_mtls_rule_federation import _api

_TAG = "fedsuite-doors"
DOOR = "tools"                    # 90-MV point 1: the room tools open the doors they have; "route" sends every door to the route
SEEN_S = 30.0                     # a notice is written after the commit, best effort (services/chat_service.notify_room_invitation)
QUIET_S = 12.0                    # how long a "nothing came" is watched, after the same reader found the positive case
CONTACTS_ONLY = "this person accepts new threads from existing contacts only"
ALREADY_PENDING = "that member is already pending here"
OWNS_THE_ROOM = "that member owns this room: the owner may come back at any time by joining"
DEAD_LINK = "This link does not work any more."
NOT_IN_ROOM = "only a member who is in the room is made a moderator"
NOT_MODERATOR = "that member is not a moderator"
ORG_ROOM = ("this room belongs to an organization that member may not name, so it cannot pass to them; take the organization off "
            "the room first")
LISTING_KEYS = {"conversation_id", "address", "title", "topic", "owner", "members", "join_rule"}
NOTICE = "chat.request"
AGENT_TOLD = "chat.request.received"


# ── the doors: one place, the route now ─────────────────────────────────────────────────────────────────────────────

# a thread's lines and the list of threads are read at most 50 at a time (routers/chat.py, le=PAGE_MAX and le=LIST_MAX): a read
# over the bound is the route's 422, and every leg reading it read nothing (90-MV, the pair of V0690)
_ROUTES = {
    "open": ("POST", "/api/v1/chat/rooms"),
    "room": ("GET", "/api/v1/chat/rooms/{c}"),
    "act": ("POST", "/api/v1/chat/rooms/{c}/act"),
    "join": ("POST", "/api/v1/chat/rooms/{c}/join"),
    "join_by_address": ("POST", "/api/v1/chat/rooms/join"),
    "make_link": ("POST", "/api/v1/chat/rooms/{c}/links"),
    "withdraw_link": ("DELETE", "/api/v1/chat/rooms/{c}/links/{link}"),
    "links": ("GET", "/api/v1/chat/rooms/{c}/links"),
    "press_link": ("POST", "/api/v1/chat/room-links/join"),
    "listed": ("GET", "/api/v1/chat/listed-rooms?q={q}"),
    "accept": ("POST", "/api/v1/chat/conversations/{c}/accept"),
    "decline": ("POST", "/api/v1/chat/conversations/{c}/decline"),
    "leave": ("POST", "/api/v1/chat/conversations/{c}/leave"),
    "say": ("POST", "/api/v1/chat/conversations/{c}/messages"),
    "lines": ("GET", "/api/v1/chat/conversations/{c}/messages?limit=50"),
    "threads": ("GET", "/api/v1/chat/conversations?state={state}&limit=50"),
    "policy": ("PUT", "/api/v1/chat/contact-policy/me"),
    "block": ("POST", "/api/v1/chat/blocks"),
    "bell": ("GET", "/api/v1/notifications/feed?limit=100"),
    "pins": ("GET", "/api/v1/chat/conversations/{c}/pins"),
    "edit": ("PUT", "/api/v1/chat/conversations/{c}/messages/{m}"),
    "take_back": ("DELETE", "/api/v1/chat/conversations/{c}/messages/{m}"),
    "react": ("PUT", "/api/v1/chat/conversations/{c}/messages/{m}/reactions/{w}"),
    "unreact": ("DELETE", "/api/v1/chat/conversations/{c}/messages/{m}/reactions/{w}"),
    "pin": ("PUT", "/api/v1/chat/conversations/{c}/messages/{m}/pin"),
    "unpin": ("DELETE", "/api/v1/chat/conversations/{c}/messages/{m}/pin"),
    "erase": ("POST", "/api/v1/chat/conversations/{c}/messages/{m}/erase"),           # 90-ER (90-MV point 4)
    "history": ("GET", "/api/v1/chat/conversations/{c}/messages/{m}/history"),
    "org_room": ("POST", "/api/v1/chat/org-rooms/{org}/open"),
}
_ADDRESS: Dict[str, str] = {}     # a room's address by its conversation_id, from its opening: joinChatRoom joins by address
_TOOL_SAID = re.compile(r"returned HTTP (\d{3}):\s?(.*)\Z", re.S)
TOOL_DOORS = frozenset({"open", "join", "join_by_address", "press_link", "listed", "act", "make_link", "withdraw_link", "links",
                        "edit", "take_back", "react", "unreact", "pin", "unpin", "erase"})


async def _door(rig, label: str, door: str, body: Optional[Dict[str, Any]] = None, **part: str) -> Tuple[int, Any]:
    """One door as `label` (a flow's own person `<frame>~<marker>`, or a frame's admin): (status, answer)."""
    assert DOOR in ("route", "tools"), DOOR
    if DOOR == "tools" and door in TOOL_DOORS:
        return await _tool_door(rig, label, door, dict(body or {}), part)
    method, path = _ROUTES[door]
    return await _api(rig, label, method, path.format(**part), body)


async def _tool(rig, label: str, tool: str, args: Dict[str, Any], done: int = 200) -> Tuple[int, Any]:
    """A room tool as `label`, answered in the route's terms: (status, answer). The tool hands on the route's body only on
    200, 201 or 202, so its success stands as the route's own code for that door (`done`: 201 where the route makes
    something). A refusal comes back as "Error: <tool> returned HTTP <code>: <the route's sentence>" (mcp/tools_agent
    _chat_request), and is answered as that code and {"detail": sentence}; words without a code are the tool's own refusal
    before any route (status 0)."""
    answer, refused = await _call(rig, label, tool, {k: v for k, v in args.items() if v is not None})
    words = refused or (str(answer["error"]) if isinstance(answer, dict) and answer.get("error") else "")
    if not words:
        return done, answer
    said = _TOOL_SAID.search(words.strip())
    if said:
        return int(said.group(1)), {"detail": said.group(2).strip(), "tool": tool}
    return 0, {"detail": words, "tool": tool}


async def _tool_door(rig, label: str, door: str, body: Dict[str, Any], part: Dict[str, str]) -> Tuple[int, Any]:
    """90-MV point 1: the door through the room tool that opens it, each named here so a reader of the suite finds its call."""
    c, m = part.get("c"), part.get("m")
    if door == "open":
        return await _tool(rig, label, "openChatRoom", {k: body.get(k) for k in ("title", "topic", "join_rule")}, 201)
    if door == "join":                                  # a room hosted here, joined by its address: the same local join
        return await _tool(rig, label, "joinChatRoom", {"address": _ADDRESS.get(str(c)) or f"room:{c}@unknown"})
    if door == "join_by_address":
        return await _tool(rig, label, "joinChatRoom", {"address": body.get("address")})
    if door == "press_link":
        return await _tool(rig, label, "joinChatRoom", {"secret": body.get("secret"), "host": body.get("host") or None})
    if door == "listed":
        return await _tool(rig, label, "findChatRooms", {"q": part.get("q")})
    if door == "act":
        return await _tool(rig, label, "actInChatRoom",
                           {"conversation_id": c, **{k: body.get(k) for k in ("action", "member", "value")}})
    if door == "make_link":
        return await _tool(rig, label, "chatRoomLinks", {"action": "make", "conversation_id": c}, 201)
    if door == "withdraw_link":
        return await _tool(rig, label, "chatRoomLinks", {"action": "take_back", "conversation_id": c, "link_id": part.get("link")})
    if door == "links":
        return await _tool(rig, label, "chatRoomLinks", {"action": "list", "conversation_id": c})
    assert door in ("edit", "take_back", "react", "unreact", "pin", "unpin", "erase"), door
    return await _tool(rig, label, "changeChatMessage", {"conversation_id": c, "message_id": m, "action": door,
                                                         "body": body.get("body"), "word": part.get("w"),
                                                         "reason": body.get("reason")})


def _said(answer: Any) -> str:
    """A refusal's sentence: the route's top-level detail (problem+json), or the wrapper's words."""
    if isinstance(answer, dict):
        err = answer.get("error")
        return str(answer.get("detail") or (err.get("detail") if isinstance(err, dict) else err) or "")
    return str(answer or "")


def _refused_with(st: int, answer: Any, code: Any, sentence: str) -> bool:
    """One status, or a set of them (90-MZ: a door that refuses who asked holds MAY_NOT), and the door's sentence."""
    return (st in code if isinstance(code, (set, frozenset)) else st == code) and sentence in _said(answer)


# ── what a person sees ──────────────────────────────────────────────────────────────────────────────────────────────

async def _person(rig, label: str, people: List[Tuple[str, str]]) -> Dict[str, Any]:
    """A person of the flow's own on `label`'s frame: rig label and developer id (its key is dev:<id>)."""
    who = await own_developer.register(rig, label, _ADMIN[label], _TAG, people)
    me, refused = await _call(rig, who, "getMyDeveloperProfile", {})
    pid = (me or {}).get("id") or (me or {}).get("developer_id") if isinstance(me, dict) else None
    if refused or not pid:
        raise PreconditionUnmet(f"the flow's own person on {label} has no developer id: {refused or str(me)[:120]}")
    return {"label": who, "id": int(pid), "key": f"dev:{int(pid)}", "frame": label, "email": me.get("email")}


async def _open(rig, owner: Dict[str, Any], rule: str, title: str) -> Optional[Dict[str, Any]]:
    st, room = await _door(rig, owner["label"], "open", {"title": title, "join_rule": rule})
    if st == 201 and isinstance(room, dict) and room.get("conversation_id"):
        if room.get("address"):
            _ADDRESS[str(room["conversation_id"])] = str(room["address"])
        _note_room(_A, room["conversation_id"], lambda r, _l, m, e, b=None: _api(r, owner["label"], m, e, b))
        return room
    return None


async def _requests(rig, who: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    st, page = await _door(rig, who["label"], "threads", state="requests")
    items = page.get("conversations") if st == 200 and isinstance(page, dict) else None
    return items if isinstance(items, list) else None


async def _invited_to(rig, who: Dict[str, Any], title: str) -> Optional[bool]:
    """Whether the room titled `title` waits in `who`'s requests as an invitation (None: the requests could not be read)."""
    items = await _requests(rig, who)
    if items is None:
        return None
    return any(isinstance(i, dict) and i.get("title") == title and i.get("invitation") is True for i in items)


async def _notices(rig, who: Dict[str, Any], title: str) -> Optional[int]:
    """How many chat.request notices about the room titled `title` stand in `who`'s bell (None: unread)."""
    st, feed = await _door(rig, who["label"], "bell")
    entries = feed.get("entries") if st == 200 and isinstance(feed, dict) else None
    if not isinstance(entries, list):
        return None
    return sum(1 for e in entries if isinstance(e, dict) and e.get("type_key") == NOTICE and title in str(e.get("title") or ""))


async def _settled_count(rig, who: Dict[str, Any], title: str, want: int) -> Optional[int]:
    """The notice count once it reached `want` (or the wait ran out), watched a little longer for a second one."""
    async def reached():
        n = await _notices(rig, who, title)
        return n if (n is not None and n >= want) else None
    n = await _until(reached, SEEN_S, every=2.0)
    if n is None:
        return await _notices(rig, who, title)
    await asyncio.sleep(3.0)
    return await _notices(rig, who, title)


async def _stays(fn, budget: Optional[float] = None) -> bool:
    """True when `fn` keeps answering a falsy value (never None) for `budget` seconds (QUIET_S, read when called)."""
    end = time.monotonic() + (QUIET_S if budget is None else budget)
    while time.monotonic() < end:
        v = await fn()
        if v is None or v:
            return False
        await asyncio.sleep(2.0)
    return True


async def _seats(rig, owner: Dict[str, Any], conv: str) -> Optional[Dict[str, Dict[str, Any]]]:
    """The room's members as its owner reads them: key -> {role, state}; None when unread."""
    st, info = await _door(rig, owner["label"], "room", c=conv)
    if st != 200 or not isinstance(info, dict) or not isinstance(info.get("members"), list):
        return None
    return {str(m.get("key")): m for m in info["members"] if isinstance(m, dict)}


async def _mine(rig, who: Dict[str, Any], conv: str) -> Tuple[Optional[str], Optional[str]]:
    st, info = await _door(rig, who["label"], "room", c=conv)
    return (info.get("my_role"), info.get("my_state")) if st == 200 and isinstance(info, dict) else (None, None)


async def _unread(rig, who: Dict[str, Any], conv: str) -> Optional[int]:
    st, page = await _door(rig, who["label"], "threads", state="active")
    items = page.get("conversations") if st == 200 and isinstance(page, dict) else None
    row = next((i for i in items or [] if isinstance(i, dict) and i.get("id") == conv), None)
    return int(row.get("unread") or 0) if row else None


async def _arrivals(rig, reader: Dict[str, Any], conv: str) -> Optional[List[Dict[str, Any]]]:
    """The room's own lines about somebody coming in (room.join, room.ask), as `reader` reads them."""
    st, page = await _door(rig, reader["label"], "lines", c=conv)
    lines = page.get("messages") if st == 200 and isinstance(page, dict) else None
    if not isinstance(lines, list):
        return None
    return [m for m in lines if isinstance(m, dict) and m.get("kind") == "system" and m.get("body") in ("room.join", "room.ask")]


async def _say(rig, who: Dict[str, Any], conv: str, text: str) -> int:
    return (await _line(rig, who, conv, text))[0]


async def _line(rig, who: Dict[str, Any], conv: str, text: str, reply_to: Optional[str] = None,
                card: Optional[Dict[str, Any]] = None) -> Tuple[int, Optional[str]]:
    """Post one line (an answer to `reply_to`; a card instead of words): (status, its message id)."""
    body: Dict[str, Any] = {"body": text, "client_ref": uuid.uuid4().hex[:16]}
    if reply_to:
        body["reply_to"] = reply_to
    if card is not None:
        body = {"kind": "card", "card": card, "client_ref": body["client_ref"]}
    st, said = await _door(rig, who["label"], "say", body, c=conv)
    msg = said.get("message") if isinstance(said, dict) else None
    return st, (str(msg["id"]) if isinstance(msg, dict) and msg.get("id") else None)


async def _read_line(rig, reader: Dict[str, Any], conv: str, mid: Optional[str]) -> Optional[Dict[str, Any]]:
    """The line `mid` as `reader` reads the thread (body, edited_at, deleted, reactions); None when it is not there."""
    st, page = await _door(rig, reader["label"], "lines", c=conv)
    lines = page.get("messages") if st == 200 and isinstance(page, dict) else None
    return next((x for x in lines or [] if isinstance(x, dict) and str(x.get("id")) == str(mid)), None)


async def _pinned(rig, reader: Dict[str, Any], conv: str) -> Optional[List[str]]:
    """The ids of the thread's pinned lines as `reader` reads them; None when unread."""
    st, page = await _door(rig, reader["label"], "pins", c=conv)
    pins = page.get("pins") if st == 200 and isinstance(page, dict) else None
    if not isinstance(pins, list):
        return None
    return [str((x.get("message") or {}).get("id")) for x in pins if isinstance(x, dict)]


def _reacted(line: Optional[Dict[str, Any]], word: str) -> Optional[int]:
    """How many reacted `word` on the line as read (0 when nobody); None when the line was not read."""
    if not isinstance(line, dict):
        return None
    row = next((r for r in line.get("reactions") or [] if isinstance(r, dict) and r.get("key") == word), None)
    return int(row.get("count") or 0) if row else 0


def _title(what: str) -> str:
    return f"{_TAG} {what} {uuid.uuid4().hex[:8]}"


async def _keyed(rig, label: str, key: str) -> str:
    """91-MT group 6: the label whose calls carry `key` as the bearer (rig.keyed)."""
    return rig.keyed(label, key)


async def _owner_key(rig, owner: Dict[str, Any]) -> Tuple[Optional[str], Optional[Any], str]:
    """91-MT group 6: a developer key the owner makes for itself: (the label that calls with it, its id, why there is none).
    The key itself goes into no leg: a refused creation names only its words."""
    made, refused = await _call(rig, owner["label"], "createApiKey", {"key_name": _title("key")[:60]})
    made = made if isinstance(made, dict) else {}
    info = made.get("api_key_info") if isinstance(made.get("api_key_info"), dict) else {}
    key = "" if refused else str(made.get("plain_api_key") or "")
    if not key:
        return None, info.get("id"), f"no developer key of the owner's own: {refused or 'the answer holds none'}"[:200]
    return await _keyed(rig, owner["label"], key), info.get("id"), ""


async def _open_links(rig, owner: Dict[str, Any], conv: str) -> Optional[List[str]]:
    """The room's open links as its owner reads them (chatRoomLinks list): their ids; None when unread."""
    st, page = await _door(rig, owner["label"], "links", c=conv)
    found = page.get("links") if st == 200 and isinstance(page, dict) else None
    return sorted(str(x.get("link_id")) for x in found if isinstance(x, dict)) if isinstance(found, list) else None


async def _retire(rig, people: List[Tuple[str, str]], left: List[str]) -> None:
    left.extend(await own_developer.retire(rig, people))


# ── 1. invitations ──────────────────────────────────────────────────────────────────────────────────────────────────

INVITATION_LEGS = [
    "an_invitation_waits_in_their_requests_and_seats_nobody", "the_invitation_tells_them_once",
    "a_declined_invitation_stays_declined", "invited_again_they_are_told_again",
    "a_contacts_only_person_is_not_asked_again", "a_contacts_only_person_is_not_invited_by_a_stranger",
    "an_anyone_room_makes_nobody_a_contact", "a_room_both_were_seated_in_makes_them_contacts",
    "a_blocker_is_told_nothing_and_the_inviter_sees_nothing", "an_invited_agents_owner_is_told_once",
    "across_the_border_the_invitation_waits_at_home_and_tells_once",
    "across_the_border_a_second_invitation_waits_for_the_first", "across_the_border_the_declined_copy_stays_away",
]


@federation_test(
    name="room_doors_invitations",
    category="chat_federation",
    budget_sec=420.0,
    severity="high",
    requires=_REQUIRES,
    tags=["chat", "ourchat", "rooms", "cross_frame", "v0690", "90-MV"],
)
async def test_room_doors_invitations(rig: FederationTestRig) -> AssertionResult:
    """An invitation by name, its notice, a decline, the contact rule and a block, here and across the border."""
    async def body(legs: _Legs, made, hooks, own) -> None:
        base = await _frames(rig)
        people: List[Tuple[str, str]] = []
        left: List[str] = []
        try:
            owner = {"label": own[_A], **(await _person_of(rig, own[_A]))}
            far = {"label": own[_B], **(await _person_of(rig, own[_B]))}
            p = await _person(rig, _A, people)
            c = await _person(rig, _A, people)
            k = await _person(rig, _A, people)
            title = _title("invited")
            room = await _open(rig, owner, "invited", title)
            if not legs.check("an_invitation_waits_in_their_requests_and_seats_nobody", room is not None, {"open": room}) or not room:
                return
            conv = room["conversation_id"]
            st, first = await _door(rig, owner["label"], "act", {"action": "invite", "member": p["key"]}, c=conv)
            waits = await _until(lambda: _invited_to(rig, p, title), SEEN_S, every=2.0)
            seats = await _seats(rig, owner, conv) or {}
            legs.check("an_invitation_waits_in_their_requests_and_seats_nobody",
                       st == 200 and waits is True and (seats.get(p["key"]) or {}).get("state") == "pending"
                       and [s for s in seats.values() if s.get("state") == "active"] == [seats.get(owner["key"])],
                       {"invite": st, "answer": first, "in_requests": waits, "seat": seats.get(p["key"])})
            told = await _settled_count(rig, p, title, 1)
            legs.check("the_invitation_tells_them_once", told == 1, {"notices": told})

            st_d, declined = await _door(rig, p["label"], "decline", c=conv)
            gone = await _until(lambda: _not(_invited_to(rig, p, title)), SEEN_S, every=2.0)
            seats = await _seats(rig, owner, conv) or {}
            legs.check("a_declined_invitation_stays_declined",
                       st_d == 200 and gone is True and p["key"] not in seats and await _notices(rig, p, title) == told,
                       {"decline": st_d, "answer": declined, "seat": seats.get(p["key"])})

            st2, again = await _door(rig, owner["label"], "act", {"action": "invite", "member": p["key"]}, c=conv)
            waits2 = await _until(lambda: _invited_to(rig, p, title), SEEN_S, every=2.0)
            told2 = await _settled_count(rig, p, title, (told or 0) + 1)
            legs.check("invited_again_they_are_told_again", st2 == 200 and waits2 is True and told2 == (told or 0) + 1,
                       {"invite": st2, "answer": again, "in_requests": waits2, "notices": told2})

            await _door(rig, p["label"], "decline", c=conv)
            st_p, _ = await _door(rig, p["label"], "policy", {"policy": "contacts"})
            st3, third = await _door(rig, owner["label"], "act", {"action": "invite", "member": p["key"]}, c=conv)
            quiet = await _stays(lambda: _invited_to(rig, p, title))
            legs.check("a_contacts_only_person_is_not_asked_again",
                       st_p == 200 and _refused_with(st3, third, 403, CONTACTS_ONLY) and quiet and await _notices(rig, p, title) == told2,
                       {"policy": st_p, "invite": st3, "answer": third, "stays_away": quiet})

            st_cp, _ = await _door(rig, c["label"], "policy", {"policy": "contacts"})
            st4, fourth = await _door(rig, owner["label"], "act", {"action": "invite", "member": c["key"]}, c=conv)
            legs.check("a_contacts_only_person_is_not_invited_by_a_stranger",
                       st_cp == 200 and _refused_with(st4, fourth, 403, CONTACTS_ONLY) and await _notices(rig, c, title) == 0,
                       {"policy": st_cp, "invite": st4, "answer": fourth})

            open_room = await _open(rig, owner, "anyone", _title("anyone"))
            st_cj, _ = await _door(rig, c["label"], "join", c=open_room["conversation_id"]) if open_room else (0, None)
            target1 = await _open(rig, owner, "invited", _title("met-in-an-anyone-room"))
            st_ca, met = await _door(rig, owner["label"], "act", {"action": "invite", "member": c["key"]},
                                     c=target1["conversation_id"]) if target1 else (0, None)
            legs.check("an_anyone_room_makes_nobody_a_contact",
                       open_room is not None and st_cj == 200 and _refused_with(st_ca, met, 403, CONTACTS_ONLY),
                       {"join_anyone_room": st_cj, "invite": st_ca, "answer": met})
            asked = await _open(rig, owner, "request", _title("asked"))
            st_ask, _ = await _door(rig, c["label"], "join", c=asked["conversation_id"]) if asked else (0, None)
            st_acc, _ = await _door(rig, owner["label"], "act", {"action": "accept", "member": c["key"]},
                                    c=asked["conversation_id"]) if asked else (0, None)
            title5 = _title("known")
            target2 = await _open(rig, owner, "invited", title5)
            st_cb, known = await _door(rig, owner["label"], "act", {"action": "invite", "member": c["key"]},
                                       c=target2["conversation_id"]) if target2 else (0, None)
            told_c = await _settled_count(rig, c, title5, 1)
            legs.check("a_room_both_were_seated_in_makes_them_contacts",
                       asked is not None and st_ask == 200 and st_acc == 200 and st_cb == 200 and told_c == 1,
                       {"ask": st_ask, "accept": st_acc, "invite": st_cb, "answer": known, "notices": told_c})

            st_b, _ = await _door(rig, k["label"], "block", {"ptype": "developer", "developer_id": owner["id"]})
            st5, fifth = await _door(rig, owner["label"], "act", {"action": "invite", "member": k["key"]}, c=conv)
            seats = await _seats(rig, owner, conv) or {}
            same = isinstance(fifth, dict) and isinstance(first, dict) and sorted(fifth) == sorted(first)
            quiet = await _stays(lambda: _invited_to(rig, k, title))
            legs.check("a_blocker_is_told_nothing_and_the_inviter_sees_nothing",
                       st_b in (200, 201) and st5 == 200 and same and (seats.get(k["key"]) or {}).get("state") == "pending"
                       and quiet and await _notices(rig, k, title) == 0,
                       {"block": st_b, "invite": st5, "answer": fifth, "seat": seats.get(k["key"]), "stays_away": quiet})

            ag = await _agent(rig, p["label"], "invited", made)
            hook = await _hook(rig, p["label"], [AGENT_TOLD], hooks)
            st6, _ = await _door(rig, owner["label"], "act", {"action": "invite", "member": f"agt:{ag['did'].lower()}"}, c=conv)

            async def agent_told():
                got = await _told(rig, p["label"], hook, AGENT_TOLD, conv)
                return got if got else None
            got = await _until(agent_told, SEEN_S, every=2.0)
            await asyncio.sleep(3.0)
            got = await _told(rig, p["label"], hook, AGENT_TOLD, conv)
            legs.check("an_invited_agents_owner_is_told_once",
                       st6 == 200 and got is not None and len(got) == 1 and got[0].get("recipient_agent_did") == ag["did"],
                       {"invite": st6, "deliveries": len(got) if got is not None else None})

            far_key = f"{far['key']}@{base[_B]}"
            st7, _ = await _door(rig, owner["label"], "act", {"action": "invite", "member": far_key}, c=conv)
            home = await _until(lambda: _invited_to(rig, far, title), SEEN_S * 1.5, every=2.0)
            told_far = await _settled_count(rig, far, title, 1)
            legs.check("across_the_border_the_invitation_waits_at_home_and_tells_once",
                       st7 == 200 and home is True and told_far == 1, {"invite": st7, "at_home": home, "notices": told_far})
            items = await _requests(rig, far) or []
            copy = next((i.get("id") for i in items if isinstance(i, dict) and i.get("title") == title), None)
            st_fd, _ = await _door(rig, far["label"], "decline", c=str(copy)) if copy else (0, None)
            st8, eighth = await _door(rig, owner["label"], "act", {"action": "invite", "member": far_key}, c=conv)
            legs.check("across_the_border_a_second_invitation_waits_for_the_first",
                       st_fd == 200 and _refused_with(st8, eighth, 409, ALREADY_PENDING),
                       {"decline_at_home": st_fd, "invite": st8, "answer": eighth})
            n_far = await _notices(rig, far, title)
            st_t, _ = await _door(rig, owner["label"], "act", {"action": "topic", "value": f"{_TAG} the room speaks again"}, c=conv)
            quiet = await _stays(lambda: _invited_to(rig, far, title), QUIET_S * 1.5)
            legs.check("across_the_border_the_declined_copy_stays_away",
                       st_t == 200 and quiet and n_far is not None and await _notices(rig, far, title) == n_far,
                       {"topic": st_t, "stays_away": quiet})
        finally:
            await _retire(rig, people, left)
            if left:
                legs.evidence["people_left"] = left

    return await _run(rig, INVITATION_LEGS, "an invitation by name, its notice, a decline, the contact rule and a block, "
                                            "here and across the border", body, owners=True)


async def _person_of(rig, label: str) -> Dict[str, Any]:
    """The flow's own owner `_run` registered (`<frame>~<marker>`): its developer id and key."""
    me, refused = await _call(rig, label, "getMyDeveloperProfile", {})
    pid = (me or {}).get("id") or (me or {}).get("developer_id") if isinstance(me, dict) else None
    if refused or not pid:
        raise PreconditionUnmet(f"the flow's own owner {label} has no developer id: {refused or str(me)[:120]}")
    return {"id": int(pid), "key": f"dev:{int(pid)}", "frame": label.split("~")[0]}


async def _not(answer) -> Optional[bool]:
    v = await answer
    return None if v is None else (not v) or None


# ── 2. links and the search ─────────────────────────────────────────────────────────────────────────────────────────

LINK_LEGS = [
    "a_link_seats_one_person", "a_used_link_answers_like_an_unknown_one", "a_withdrawn_link_answers_like_an_unknown_one",
    "a_link_seats_a_person_of_the_other_registry", "a_reply_on_the_copy_quotes_its_line",
    "the_search_shows_only_listed_rooms", "the_search_shows_no_line",
    "a_line_is_changed_by_its_writer_only", "a_reaction_counts_once_a_person_and_comes_off", "in_a_room_its_owner_pins",
    "a_line_taken_back_leaves_its_tombstone",
] + [
    # 91-MT group 2: who may not, in a room: a person outside it, a plain member, a person without an invitation
    "a_person_outside_the_room_neither_acts_nor_links_in_it", "a_plain_member_neither_acts_nor_links_nor_takes_a_link_back",
    "a_person_without_an_invitation_does_not_join_an_invited_room",
]
KEY_LEGS = ["the_owners_key_does_not_act_in_its_room", "the_owners_key_makes_no_link", "the_owners_key_does_not_change_its_line"]
LINK_LEGS += KEY_LEGS
NOT_WRITER = "only whoever wrote a message changes it"
# 91-MT group 6: a room's acts, making a link and changing a line are done signed in (the routes' get_current_actor_for_read);
# the room tool answers the route's refusal of a developer key in its own words (mcp/tools_agent.KEY_CANNOT, 90-RT), before
# any status reaches the caller, which _tool reads as status 0
KEY_CANNOT = "An API key cannot do it"
KEY_SAYS = frozenset({0})
ROOM_PINS = "in a room its owner and moderators pin"
TAKEN_BACK = "this message was taken back"
# 91-MT group 2: services/chat_rooms.room_action, services/chat_room_links._inviter, services/chat_rooms (join)
NOT_OPERATOR = "room operations need the room's owner or a moderator"
NOT_INVITER = "in this room only the owner and moderators invite"
BY_INVITATION = "this room is by invitation: ask one of its members for an invite"


@federation_test(
    name="room_doors_links_and_search",
    category="chat_federation",
    budget_sec=420.0,                 # 90-MV point 1: the line legs add a room and about 25 calls
    severity="high",
    requires=_REQUIRES,
    tags=["chat", "ourchat", "rooms", "cross_frame", "v0690", "90-MV"],
)
async def test_room_doors_links_and_search(rig: FederationTestRig) -> AssertionResult:
    """A link seats one person once, dead links answer alike, and the search shows listed rooms without their lines."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT   # 90-MZ: who may change a line

    async def body(legs: _Legs, made, hooks, own) -> None:
        await _frames(rig)
        people: List[Tuple[str, str]] = []
        left: List[str] = []
        key_ids: List[Any] = []
        try:
            owner = {"label": own[_A], **(await _person_of(rig, own[_A]))}
            far = {"label": own[_B], **(await _person_of(rig, own[_B]))}
            p = await _person(rig, _A, people)
            p2 = await _person(rig, _A, people)
            prefix = _title("listed")
            room = await _open(rig, owner, "request", f"{prefix} one")
            if not legs.check("a_link_seats_one_person", room is not None, {"open": room}) or not room:
                return
            conv = room["conversation_id"]
            st_l, link = await _door(rig, owner["label"], "make_link", {}, c=conv)
            secret = link.get("secret") if isinstance(link, dict) else None
            st_j, joined = await _door(rig, p["label"], "press_link", {"secret": secret or "x" * 32})
            seats = await _seats(rig, owner, conv) or {}
            active = sorted(k for k, s in seats.items() if s.get("state") == "active")
            legs.check("a_link_seats_one_person",
                       st_l == 201 and bool(secret) and st_j == 200 and active == sorted([owner["key"], p["key"]]),
                       {"make": st_l, "press": st_j, "answer": joined, "active": active})

            st_u, used = await _door(rig, p2["label"], "press_link", {"secret": secret or "x" * 32})
            st_n, unknown = await _door(rig, p2["label"], "press_link", {"secret": secrets.token_urlsafe(24)})
            seats = await _seats(rig, owner, conv) or {}
            legs.check("a_used_link_answers_like_an_unknown_one",
                       _refused_with(st_u, used, 404, DEAD_LINK) and _refused_with(st_n, unknown, 404, DEAD_LINK)
                       and p2["key"] not in seats, {"used": [st_u, _said(used)], "unknown": [st_n, _said(unknown)]})

            st_l2, link2 = await _door(rig, owner["label"], "make_link", {}, c=conv)
            lid = str((link2 or {}).get("link_id") or "") if isinstance(link2, dict) else ""
            st_w, _ = await _door(rig, owner["label"], "withdraw_link", c=conv, link=lid or "none")
            st_x, withdrawn = await _door(rig, p2["label"], "press_link", {"secret": (link2 or {}).get("secret") or "x" * 32})
            seats = await _seats(rig, owner, conv) or {}
            legs.check("a_withdrawn_link_answers_like_an_unknown_one",
                       st_l2 == 201 and bool(lid) and st_w == 200 and _refused_with(st_x, withdrawn, 404, DEAD_LINK)
                       and p2["key"] not in seats, {"make": st_l2, "withdraw": st_w, "press": [st_x, _said(withdrawn)]})

            before_word = f"q{uuid.uuid4().hex[:10]}"         # 90-KL: a line from before the far member came
            st_0, mid0 = await _line(rig, owner, conv, f"{_TAG} a line before the far member came {before_word}")
            st_l3, link3 = await _door(rig, owner["label"], "make_link", {}, c=conv)
            link3 = link3 if isinstance(link3, dict) else {}
            st_f, far_joined = await _door(rig, far["label"], "press_link",
                                           {"secret": link3.get("secret") or "x" * 32, "host": link3.get("host_registry")})

            async def far_seated():
                s = await _seats(rig, owner, conv) or {}
                return [k for k, m in s.items() if m.get("remote") and m.get("state") == "active"] or None
            remote = await _until(far_seated, SEEN_S, every=2.0)
            legs.check("a_link_seats_a_person_of_the_other_registry", st_l3 == 201 and st_f == 200 and bool(remote)
                       and len(remote) == 1, {"make": st_l3, "press_at_home": st_f, "answer": far_joined, "remote": remote})

            # 90-KL: on the far member's copy an answer quotes its line by the copy's own id, found by the host's number
            # (message.reply_to_seq): an answer to a member's line here, and the owner's answer to the far member's own line.
            # An answer to a line from before the far member came stands on the copy without a quote: the copy holds no
            # such line (a copy holds only what was delivered after its first member was seated)
            copy = str((far_joined or {}).get("conversation_id") or "") if isinstance(far_joined, dict) else ""
            w1, w2, a0, a1, a2 = (f"{c}{uuid.uuid4().hex[:10]}" for c in "rstuv")      # each in one line only
            st_1, mid1 = await _line(rig, owner, conv, f"{_TAG} a line of a member here {w1}")
            st_2, said2 = (await _door(rig, far["label"], "say", {"body": f"{_TAG} a line of the far member {w2}",
                                                                   "client_ref": uuid.uuid4().hex[:16]}, c=copy)
                           if copy else (0, {"detail": "no copy: the far member was not seated"}))
            # the route answers {"message": <the relay's receipt>, "my_state": ...} (routers/chat.py post_message): the host's
            # number stands in the receipt, one level down (90-KL, the pair of V0690)
            receipt = said2.get("message") if isinstance(said2, dict) else None
            seq2 = receipt.get("host_seq") if isinstance(receipt, dict) else None
            mid2 = next((str(x.get("id")) for x in await _thread(rig, owner, conv) or []
                         if seq2 is not None and x.get("seq") == seq2), None)
            st_a1, _r1 = await _line(rig, p, conv, f"{_TAG} an answer {a1}", reply_to=mid1)
            st_a2, _r2 = await _line(rig, owner, conv, f"{_TAG} an answer {a2}", reply_to=mid2)
            st_a0, _r0 = await _line(rig, p, conv, f"{_TAG} an answer {a0}", reply_to=mid0)

            async def answered_there():
                lines_b = await _thread(rig, far, copy) if copy else None
                found = {w: next((x for x in lines_b or [] if _holds(x.get("body"), w)), None) for w in (w1, w2, a0, a1, a2)}
                return (found, lines_b) if all(found.values()) else None
            there = await _until(answered_there, ERASE_S, every=2.0)
            found, lines_b = there if there else ({}, None)
            q = {w: found.get(w) or {} for w in (w1, w2, a0, a1, a2)}
            legs.check("a_reply_on_the_copy_quotes_its_line",
                       st_0 == 201 and bool(mid0) and st_1 == 201 and st_2 in (200, 201) and bool(mid2)
                       and (st_a1, st_a2, st_a0) == (201, 201, 201) and bool(found)
                       and q[w1].get("id") is not None and q[a1].get("reply_to") == q[w1]["id"]
                       and q[w2].get("id") is not None and q[a2].get("reply_to") == q[w2]["id"]
                       and q[a0].get("reply_to") is None and not _holds(lines_b, before_word),
                       {"before": [st_0, bool(mid0)], "here": st_1, "far_line": [st_2, _said(said2), seq2, bool(mid2)],
                        "answers": [st_a1, st_a2, st_a0], "on_the_copy": bool(found),
                        "quotes": {"a_line_here": [q[a1].get("reply_to"), q[w1].get("id")],
                                   "the_far_members_own": [q[a2].get("reply_to"), q[w2].get("id")],
                                   "from_before": q[a0].get("reply_to")}})

            st_on, _ = await _door(rig, owner["label"], "act", {"action": "listed", "value": "on"}, c=conv)
            hidden = await _open(rig, owner, "request", f"{prefix} two")
            word = f"w{uuid.uuid4().hex[:10]}"
            st_s = await _say(rig, owner, conv, f"{_TAG} a line with {word}")
            st_q, found = await _door(rig, p2["label"], "listed", q=prefix)
            rooms = found.get("rooms") if isinstance(found, dict) else found
            rooms = rooms if isinstance(rooms, list) else []
            ids = [r.get("conversation_id") for r in rooms if isinstance(r, dict)]
            legs.check("the_search_shows_only_listed_rooms",
                       st_on == 200 and hidden is not None and st_q == 200 and ids == [conv],
                       {"listed": st_on, "search": st_q, "found": ids, "unlisted": (hidden or {}).get("conversation_id")})
            st_w2, by_word = await _door(rig, p2["label"], "listed", q=word)
            words = by_word.get("rooms") if isinstance(by_word, dict) else by_word
            legs.check("the_search_shows_no_line",
                       st_s == 201 and st_q == 200 and word not in json.dumps(found, default=str)
                       and all(set(r) <= LISTING_KEYS for r in rooms if isinstance(r, dict))
                       and st_w2 == 200 and words == [], {"say": st_s, "keys": [sorted(r) for r in rooms[:1]], "by_word": words})

            # 91-MT group 6: the owner's own developer key, in the owner's own listed room: it does not unlist the room, make
            # a link or change the owner's line; each refusal in the tool's words, each thing read as before
            keyed, kid, why = await _owner_key(rig, owner)
            if kid is not None:
                key_ids.append(kid)
            if not keyed:
                for leg in KEY_LEGS:
                    legs.check(leg, False, {"key": why})
            else:
                st_ka, by_key = await _door(rig, keyed, "act", {"action": "listed", "value": "off"}, c=conv)
                st_q3, still_found = await _door(rig, p2["label"], "listed", q=prefix)
                still = still_found.get("rooms") if isinstance(still_found, dict) else still_found
                still_ids = [r.get("conversation_id") for r in still if isinstance(r, dict)] if isinstance(still, list) else None
                legs.check("the_owners_key_does_not_act_in_its_room",
                           _refused_with(st_ka, by_key, KEY_SAYS, KEY_CANNOT) and st_q3 == 200
                           and conv in (still_ids or []),
                           {"by_key": [st_ka, _said(by_key)], "search_after": [st_q3, still_ids]})
                links_before = await _open_links(rig, owner, conv)
                st_kl, link_by_key = await _door(rig, keyed, "make_link", {}, c=conv)
                links_after = await _open_links(rig, owner, conv)
                legs.check("the_owners_key_makes_no_link",
                           _refused_with(st_kl, link_by_key, KEY_SAYS, KEY_CANNOT) and links_before is not None
                           and links_after == links_before,
                           {"by_key": [st_kl, _said(link_by_key)], "open_links": [len(links_before or []),
                                                                                 None if links_after is None else len(links_after)]})
                mine = f"{_TAG} a line the owner's key tries {uuid.uuid4().hex[:6]}"
                st_km, kmid = await _line(rig, owner, conv, mine)
                st_ke, edit_by_key = await _door(rig, keyed, "edit", {"body": f"{_TAG} changed by a key"}, c=conv,
                                                 m=kmid or "none")
                kept_line = await _read_line(rig, owner, conv, kmid)
                legs.check("the_owners_key_does_not_change_its_line",
                           st_km == 201 and bool(kmid) and _refused_with(st_ke, edit_by_key, KEY_SAYS, KEY_CANNOT)
                           and (kept_line or {}).get("body") == mine and not (kept_line or {}).get("edited_at"),
                           {"line": st_km, "by_key": [st_ke, _said(edit_by_key)],
                            "read_after": {k: (kept_line or {}).get(k) for k in ("edited_at", "deleted")},
                            "kept": (kept_line or {}).get("body") == mine})

            # 91-MT group 2: p2, outside the listed room, neither unlists it nor makes a link in it; read right after: the
            # search finds the room as it did before, and its open links are as they were
            async def listed_ids(q: str) -> Optional[List[Any]]:
                st_f, got = await _door(rig, p2["label"], "listed", q=q)
                rs = got.get("rooms") if isinstance(got, dict) else got
                return [r.get("conversation_id") for r in rs if isinstance(r, dict)] if st_f == 200 and isinstance(rs, list) \
                    else None
            was_listed = await listed_ids(prefix)
            st_xa, out_act = await _door(rig, p2["label"], "act", {"action": "listed", "value": "off"}, c=conv)
            now_listed = await listed_ids(prefix)
            links_was = await _open_links(rig, owner, conv)
            st_xl, out_link = await _door(rig, p2["label"], "make_link", {}, c=conv)
            links_now = await _open_links(rig, owner, conv)
            legs.check("a_person_outside_the_room_neither_acts_nor_links_in_it",
                       _refused_with(st_xa, out_act, MAY_NOT, NOT_OPERATOR) and was_listed is not None
                       and now_listed is not None and (conv in now_listed) == (conv in was_listed)
                       and _refused_with(st_xl, out_link, MAY_NOT, NOT_INVITER) and links_was is not None
                       and links_now == links_was,
                       {"act": [st_xa, _said(out_act)], "listed": [conv in (was_listed or []), conv in (now_listed or [])],
                        "make_link": [st_xl, _said(out_link)],
                        "open_links": [None if links_was is None else len(links_was), None if links_now is None else len(links_now)]})

            # a line of the owner's in a room of its own that p2 joined, changed through changeChatMessage: by its writer
            # only, read back as the other one reads it
            lines_title = _title("lines")
            lines_room = await _open(rig, owner, "anyone", lines_title)
            lconv = str((lines_room or {}).get("conversation_id") or "none")
            st_in, _ = await _door(rig, p2["label"], "join", c=lconv)
            first, edited = f"{_TAG} a line to change {uuid.uuid4().hex[:6]}", f"{_TAG} the line changed {uuid.uuid4().hex[:6]}"
            st_m, mid = await _line(rig, owner, lconv, first)
            st_pe, by_p = await _door(rig, p2["label"], "edit", {"body": f"{_TAG} not yours"}, c=lconv, m=mid or "none")
            kept = await _read_line(rig, p2, lconv, mid)
            st_oe, _ = await _door(rig, owner["label"], "edit", {"body": edited}, c=lconv, m=mid or "none")
            changed = await _read_line(rig, p2, lconv, mid)
            legs.check("a_line_is_changed_by_its_writer_only",
                       lines_room is not None and st_in == 200 and st_m == 201 and bool(mid)
                       and _refused_with(st_pe, by_p, MAY_NOT, NOT_WRITER)
                       and (kept or {}).get("body") == first and not (kept or {}).get("edited_at")
                       and st_oe == 200 and (changed or {}).get("body") == edited and bool((changed or {}).get("edited_at")),
                       {"room": lconv, "join": st_in, "line": st_m, "by_another": [st_pe, _said(by_p)],
                        "kept": (kept or {}).get("body") == first, "by_its_writer": st_oe,
                        "read_after": {k: (changed or {}).get(k) for k in ("edited_at", "deleted")}})

            st_r1, _ = await _door(rig, p2["label"], "react", c=lconv, m=mid or "none", w="agree")
            st_r2, _ = await _door(rig, p2["label"], "react", c=lconv, m=mid or "none", w="agree")
            once = _reacted(await _read_line(rig, owner, lconv, mid), "agree")
            st_u1, _ = await _door(rig, p2["label"], "unreact", c=lconv, m=mid or "none", w="agree")
            off = _reacted(await _read_line(rig, owner, lconv, mid), "agree")
            legs.check("a_reaction_counts_once_a_person_and_comes_off",
                       st_r1 == 200 and st_r2 == 200 and once == 1 and st_u1 == 200 and off == 0,
                       {"react": [st_r1, st_r2], "count": once, "unreact": st_u1, "after": off})

            st_pp, by_member = await _door(rig, p2["label"], "pin", c=lconv, m=mid or "none")
            unpinned = await _pinned(rig, p2, lconv)
            st_op, _ = await _door(rig, owner["label"], "pin", c=lconv, m=mid or "none")
            pinned = await _pinned(rig, p2, lconv)
            st_ou, _ = await _door(rig, owner["label"], "unpin", c=lconv, m=mid or "none")
            after = await _pinned(rig, p2, lconv)
            legs.check("in_a_room_its_owner_pins",
                       _refused_with(st_pp, by_member, MAY_NOT, ROOM_PINS) and unpinned == [] and st_op == 200
                       and pinned == [mid] and st_ou == 200 and after == [],
                       {"by_a_member": [st_pp, _said(by_member)], "pins_then": unpinned, "by_the_owner": st_op,
                        "pins": pinned, "unpin": st_ou, "after": after})

            st_pt, by_p2 = await _door(rig, p2["label"], "take_back", c=lconv, m=mid or "none")
            still = await _read_line(rig, owner, lconv, mid)
            st_ot, _ = await _door(rig, owner["label"], "take_back", c=lconv, m=mid or "none")
            gone = await _read_line(rig, p2, lconv, mid)
            st_again, again = await _door(rig, owner["label"], "edit", {"body": f"{_TAG} too late"}, c=lconv, m=mid or "none")
            legs.check("a_line_taken_back_leaves_its_tombstone",
                       _refused_with(st_pt, by_p2, MAY_NOT, NOT_WRITER) and (still or {}).get("body") == edited
                       and st_ot == 200 and (gone or {}).get("deleted") is True and (gone or {}).get("body") is None
                       and _refused_with(st_again, again, 409, TAKEN_BACK),
                       {"by_another": [st_pt, _said(by_p2)], "by_its_writer": st_ot,
                        "read_after": {k: (gone or {}).get(k) for k in ("deleted", "body")}, "edit_after": [st_again, _said(again)]})

            # 91-MT group 2: p2, a plain member of the lines room, neither lists it, nor makes a link in it, nor takes the
            # owner's link back; read right after: the search finds the room as before, and its open links are the owner's
            st_ol, owners_link = await _door(rig, owner["label"], "make_link", {}, c=lconv)
            olid = str((owners_link or {}).get("link_id") or "") if isinstance(owners_link, dict) else ""
            unlisted = await listed_ids(lines_title)
            st_ma, by_member_act = await _door(rig, p2["label"], "act", {"action": "listed", "value": "on"}, c=lconv)
            still_unlisted = await listed_ids(lines_title)
            open_was = await _open_links(rig, owner, lconv)
            st_ml, by_member_link = await _door(rig, p2["label"], "make_link", {}, c=lconv)
            st_mw, by_member_back = await _door(rig, p2["label"], "withdraw_link", c=lconv, link=olid or "none")
            open_now = await _open_links(rig, owner, lconv)
            st_ow, _ = await _door(rig, owner["label"], "withdraw_link", c=lconv, link=olid or "none")
            legs.check("a_plain_member_neither_acts_nor_links_nor_takes_a_link_back",
                       st_in == 200 and st_ol == 201 and bool(olid)
                       and _refused_with(st_ma, by_member_act, MAY_NOT, NOT_OPERATOR) and unlisted is not None
                       and still_unlisted is not None and (lconv in still_unlisted) == (lconv in unlisted)
                       and _refused_with(st_ml, by_member_link, MAY_NOT, NOT_INVITER)
                       and _refused_with(st_mw, by_member_back, MAY_NOT, NOT_INVITER)
                       and open_was is not None and olid in open_was and open_now == open_was,
                       {"owners_link": st_ol, "act": [st_ma, _said(by_member_act)],
                        "listed": [lconv in (unlisted or []), lconv in (still_unlisted or [])],
                        "make_link": [st_ml, _said(by_member_link)], "take_back": [st_mw, _said(by_member_back)],
                        "open_links": [None if open_was is None else len(open_was), None if open_now is None else len(open_now)],
                        "owner_takes_it_back": st_ow})

            # 91-MT group 2: p2 joins a room that is by invitation, with none: refused, and the owner's seats hold no seat
            invited_room = await _open(rig, owner, "invited", _title("invited"))
            iconv = str((invited_room or {}).get("conversation_id") or "none")
            st_ij, by_uninvited = await _door(rig, p2["label"], "join", c=iconv)
            iseats = await _seats(rig, owner, iconv)
            legs.check("a_person_without_an_invitation_does_not_join_an_invited_room",
                       invited_room is not None and _refused_with(st_ij, by_uninvited, MAY_NOT, BY_INVITATION)
                       and iseats is not None and p2["key"] not in iseats,
                       {"room": iconv, "join": [st_ij, _said(by_uninvited)],
                        "seats": None if iseats is None else sorted(iseats)})
        finally:
            for kid in key_ids:                         # 91-MT group 6: the owner's key, revoked by the owner
                _gone, refused = await _call(rig, own[_A], "revokeApiKey", {"key_id": kid})
                if refused:
                    left.append(f"the owner's key {kid}: {refused[:80]}")
            await _retire(rig, people, left)
            if left:
                legs.evidence["people_left"] = left

    return await _run(rig, LINK_LEGS, "a link seats one person once, dead links answer alike, and the search shows listed "
                                      "rooms without their lines", body, owners=True)


# ── 3. owners ───────────────────────────────────────────────────────────────────────────────────────────────────────

OWNER_LEGS = [
    "a_new_owner_says_yes_first", "the_offered_one_is_told_once",
    "a_room_of_an_organization_passes_only_to_one_who_may_name_it", "the_flows_organization_is_removed",
    "a_waiting_member_is_not_made_a_moderator",
    "a_plain_member_is_not_unmoderated", "a_join_leaves_the_owners_unread_alone", "the_owner_who_left_cannot_be_invited",
    "an_accepted_invitation_writes_its_line", "while_the_owner_is_away_others_come_in",
    "the_owner_comes_back_as_the_owner_by_joining",
    "the_owner_comes_back_as_the_owner_by_a_link",
]


@federation_test(
    name="room_doors_owners",
    category="chat_federation",
    budget_sec=360.0,
    severity="high",
    requires=_REQUIRES,
    tags=["chat", "ourchat", "rooms", "cross_frame", "v0690", "90-MV"],
)
async def test_room_doors_owners(rig: FederationTestRig) -> AssertionResult:
    """A hand-over said yes to, a room of an organization, the moderator acts' refusals, and an owner who leaves and comes back
    as the owner. While the owner is away, an invited person accepts and a person of the other registry joins, one after the
    other, so each arrival line is told by its order. The leg an_accepted_invitation_writes_its_line is red on V0690 and
    green from V0691: there POST /chat/conversations/{c}/accept (chat_service.set_state) seats the invited person without
    the room's line and leaves its role "invited", where a join, a link and the other registry's accept write the line."""
    async def body(legs: _Legs, made, hooks, own) -> None:
        await _frames(rig)
        people: List[Tuple[str, str]] = []
        left: List[str] = []
        handed: List[Tuple[Dict[str, Any], str]] = []
        org: List[str] = []
        try:
            owner = {"label": own[_A], **(await _person_of(rig, own[_A]))}
            far = {"label": own[_B], **(await _person_of(rig, own[_B]))}
            n = await _person(rig, _A, people)
            m = await _person(rig, _A, people)
            x = await _person(rig, _A, people)
            y = await _person(rig, _A, people)

            title2 = _title("handed")
            room2 = await _open(rig, owner, "anyone", title2)
            if not legs.check("a_new_owner_says_yes_first", room2 is not None, {"open": room2}) or not room2:
                return
            conv2 = room2["conversation_id"]
            st_nj, _ = await _door(rig, n["label"], "join", c=conv2)
            st_o, _ = await _door(rig, owner["label"], "act", {"action": "offer_owner", "member": n["key"]}, c=conv2)
            before = (await _mine(rig, owner, conv2), await _mine(rig, n, conv2))
            told = await _settled_count(rig, n, title2, 1)
            legs.check("the_offered_one_is_told_once", st_o == 200 and told == 1, {"offer": st_o, "notices": told})
            st_t, _ = await _door(rig, n["label"], "act", {"action": "take_offer"}, c=conv2)
            after = (await _mine(rig, owner, conv2), await _mine(rig, n, conv2))
            if after[1][0] == "owner":
                handed.append((n, conv2))
            legs.check("a_new_owner_says_yes_first",
                       st_nj == 200 and st_o == 200 and before[0][0] == "owner" and before[1][0] != "owner"
                       and st_t == 200 and after[1][0] == "owner" and after[0][0] != "owner",
                       {"join": st_nj, "offer": st_o, "before_yes": before, "take": st_t, "after_yes": after})

            made_org, refused = await _call(rig, owner["label"], "createOrganization", {
                "name": _title("rooms org"), "description": "federation suite 90-MV: a room of an organization changes hands"})
            oid = made_org.get("id") or made_org.get("organization_id") if isinstance(made_org, dict) and not refused else None
            if oid:
                org.append(str(oid))
            title3 = _title("of-an-organization")
            room3 = await _open(rig, owner, "anyone", title3) if oid else None
            conv3 = room3["conversation_id"] if room3 else None
            st_so, _ = await _door(rig, owner["label"], "act", {"action": "set_org", "value": str(oid)}, c=conv3) if conv3 else (0, None)
            st_xj, _ = await _door(rig, x["label"], "join", c=conv3) if conv3 else (0, None)
            st_yj, _ = await _door(rig, y["label"], "join", c=conv3) if conv3 else (0, None)
            st_ox, offered = await _door(rig, owner["label"], "act", {"action": "offer_owner", "member": x["key"]},
                                         c=conv3) if conv3 else (0, None)
            quiet = await _stays(lambda: _notices(rig, x, title3)) if conv3 else False
            st_inv, inv = await _api(rig, owner["label"], "POST", f"/api/v1/organizations/{oid}/invite",
                                     {"email": y["email"], "role": "admin"}) if oid and y.get("email") else (0, None)
            token = inv.get("token") if isinstance(inv, dict) else None     # never into the evidence
            st_acc, acc = await _api(rig, y["label"], "POST", f"/api/v1/organizations/invitations/{token}/accept",
                                     None) if token else (0, None)
            admin = st_acc == 200 and isinstance(acc, dict) and acc.get("role") == "admin"
            st_oy, _ = await _door(rig, owner["label"], "act", {"action": "offer_owner", "member": y["key"]},
                                   c=conv3) if conv3 and admin else (0, None)
            told_y = await _settled_count(rig, y, title3, 1) if st_oy == 200 else None
            legs.check("a_room_of_an_organization_passes_only_to_one_who_may_name_it",
                       st_so == 200 and st_xj == 200 and _refused_with(st_ox, offered, 409, ORG_ROOM) and quiet
                       and admin and st_yj == 200 and st_oy == 200 and told_y == 1
                       and await _mine(rig, owner, conv3) == ("owner", "active"),
                       {"organization": bool(oid), "refused": refused, "set_org": st_so, "join": [st_xj, st_yj],
                        "offer_to_one_who_may_not": st_ox, "answer": offered, "told_nothing": quiet, "invite": st_inv,
                        "accept": st_acc, "admin": admin, "offer_to_an_admin": st_oy, "admin_told": told_y})

            title = _title("away")
            room = await _open(rig, owner, "anyone", title)
            if not legs.check("a_waiting_member_is_not_made_a_moderator", room is not None, {"open": room}) or not room:
                return
            conv = room["conversation_id"]
            st_mj, _ = await _door(rig, m["label"], "join", c=conv)
            st_i, _ = await _door(rig, owner["label"], "act", {"action": "invite", "member": n["key"]}, c=conv)
            st_w, waiting = await _door(rig, owner["label"], "act", {"action": "moderator", "member": n["key"]}, c=conv)
            legs.check("a_waiting_member_is_not_made_a_moderator",
                       st_mj == 200 and st_i == 200 and _refused_with(st_w, waiting, 409, NOT_IN_ROOM),
                       {"join": st_mj, "invite": st_i, "moderator": [st_w, _said(waiting)]})
            st_pm, plain = await _door(rig, owner["label"], "act", {"action": "unmoderator", "member": m["key"]}, c=conv)
            legs.check("a_plain_member_is_not_unmoderated", _refused_with(st_pm, plain, 409, NOT_MODERATOR),
                       {"unmoderator": [st_pm, _said(plain)]})

            st_say = await _say(rig, m, conv, f"{_TAG} a line for the owner")

            async def one_unread():
                u = await _unread(rig, owner, conv)
                return u if u == 1 else None
            u0 = await _until(one_unread, SEEN_S, every=2.0)
            st_xj, _ = await _door(rig, x["label"], "join", c=conv)
            await asyncio.sleep(3.0)
            u1 = await _unread(rig, owner, conv)
            legs.check("a_join_leaves_the_owners_unread_alone", st_say == 201 and u0 == 1 and st_xj == 200 and u1 == 1,
                       {"say": st_say, "before_join": u0, "join": st_xj, "after_join": u1})

            st_mod, _ = await _door(rig, owner["label"], "act", {"action": "moderator", "member": m["key"]}, c=conv)
            seen = len(await _arrivals(rig, m, conv) or [])
            st_lv, _ = await _door(rig, owner["label"], "leave", c=conv)
            st_ri, reinvite = await _door(rig, m["label"], "act", {"action": "invite", "member": owner["key"]}, c=conv)
            legs.check("the_owner_who_left_cannot_be_invited",
                       st_mod == 200 and st_lv == 200 and _refused_with(st_ri, reinvite, 409, OWNS_THE_ROOM),
                       {"moderator": st_mod, "leave": st_lv, "invite": [st_ri, _said(reinvite)]})

            # 90-MV, after the pair of V0690: the accept first, read on its own; the far join after it (the docstring)
            st_na, _ = await _door(rig, n["label"], "accept", c=conv)

            async def accept_written():
                got = await _arrivals(rig, m, conv)
                return got if got is not None and len(got) >= seen + 1 else None
            after_accept = await _until(accept_written, SEEN_S, every=2.0)
            if after_accept is None:
                after_accept = await _arrivals(rig, m, conv)
            n_seat = (await _seats(rig, m, conv) or {}).get(n["key"]) or {}
            legs.check("an_accepted_invitation_writes_its_line",
                       st_na == 200 and after_accept is not None and len(after_accept) == seen + 1
                       and n_seat.get("state") == "active" and n_seat.get("role") == "member",
                       {"accept": st_na, "accept_lines": None if after_accept is None else len(after_accept) - seen,
                        "seat": [n_seat.get("role"), n_seat.get("state")]})

            base = None if after_accept is None else len(after_accept)
            st_fa, far_in = await _door(rig, far["label"], "join_by_address", {"address": room.get("address")})

            async def far_written():
                got = await _arrivals(rig, m, conv)
                return got if got is not None and base is not None and len(got) >= base + 1 else None
            lines = await _until(far_written, SEEN_S, every=2.0)
            seats = await _seats(rig, m, conv) or {}
            remote_in = [k for k, s in seats.items() if s.get("remote") and s.get("state") == "active"]
            legs.check("while_the_owner_is_away_others_come_in",
                       st_na == 200 and st_fa == 200 and (seats.get(n["key"]) or {}).get("state") == "active"
                       and len(remote_in) == 1 and lines is not None,
                       {"accept_here": st_na, "join_from_the_other_registry": st_fa, "answer": far_in, "remote": remote_in,
                        "far_join_lines": None if lines is None or base is None else len(lines) - base})

            st_back, _ = await _door(rig, owner["label"], "join", c=conv)
            legs.check("the_owner_comes_back_as_the_owner_by_joining",
                       st_back == 200 and await _mine(rig, owner, conv) == ("owner", "active"), {"join": st_back})
            st_lv2, _ = await _door(rig, owner["label"], "leave", c=conv)
            st_ml, link = await _door(rig, m["label"], "make_link", {}, c=conv)
            st_bl, _ = await _door(rig, owner["label"], "press_link", {"secret": (link or {}).get("secret") or "x" * 32}
                                   if isinstance(link, dict) else {"secret": "x" * 32})
            legs.check("the_owner_comes_back_as_the_owner_by_a_link",
                       st_lv2 == 200 and st_ml == 201 and st_bl == 200 and await _mine(rig, owner, conv) == ("owner", "active"),
                       {"leave": st_lv2, "make_link": st_ml, "press": st_bl})
        finally:
            removed = []
            for oid in org:                        # before the owner asks for its own deletion, which an open organization holds up
                st, _ = await _api(rig, owner["label"], "DELETE", f"/api/v1/organizations/{oid}", None)
                st_read, _ = await _api(rig, owner["label"], "GET", f"/api/v1/organizations/{oid}", None)
                removed.append({"delete": st, "read_after": st_read})
                if st != 200 or st_read != 404:
                    left.append(f"organization {oid} on {_A}: delete answered {st}, a read after it {st_read}")
            legs.check("the_flows_organization_is_removed",
                       bool(org) and all(r["delete"] == 200 and r["read_after"] == 404 for r in removed),
                       {"made": len(org), "removed": removed})
            for who, c in handed:                  # a room handed to a person of the flow's own is archived by them, before they go
                st, _ = await _door(rig, who["label"], "act", {"action": "archive"}, c=c)
                if st != 200:
                    left.append(f"room {c} on {_A}: its new owner's archive answered {st}")
            await _retire(rig, people, left)
            if left:
                legs.evidence["people_left"] = left

    return await _run(rig, OWNER_LEGS, "a hand-over said yes to, a room of an organization, the moderator acts' refusals, and "
                                       "an owner who leaves and comes back as the owner", body, owners=True)


# ── 4. a line erased for good (90-ER, 90-MV point 4) ────────────────────────────────────────────

ERASE_LEGS = [
    "a_member_cannot_erase_anothers_line", "a_card_about_units_stays", "an_erased_line_keeps_its_place_and_its_mark",
    "the_word_is_found_by_no_door_here", "the_word_is_found_by_no_door_there", "a_second_erase_changes_nothing",
    "the_last_line_of_an_organizations_room_leaves_its_list", "the_tools_record_keeps_no_word",
]
NOT_YOURS = "only its author, the room's owner or an administrator of this registry can erase this line"
ERASED_ALREADY = "this line is already erased"
OTHER_CARD = "only a written line and a shared file can be erased; other cards can be taken back"
CARD_CURRENCY = "SBXA"            # a request names a unit; nothing is asked of anybody and nothing is paid
ERASE_S = 60.0                    # the erase reaches the other registry through the chat queue, which runs every few seconds
RECORD_S = 20.0                   # a tool's row in the record is written as its call ends (mcp/audit)


async def _thread(rig, reader: Dict[str, Any], conv: str) -> Optional[List[Dict[str, Any]]]:
    st, page = await _door(rig, reader["label"], "lines", c=conv)
    lines = page.get("messages") if st == 200 and isinstance(page, dict) else None
    return lines if isinstance(lines, list) else None


def _holds(doc: Any, word: str) -> bool:
    return word.lower() in json.dumps(doc, default=str).lower()


async def _searched(rig, reader: Dict[str, Any], conv: str, word: str) -> Optional[List[str]]:
    """searchChat (90-MY) in one thread, as `reader`: the ids of the lines that hold `word`; None when unread."""
    st, page = await _tool(rig, reader["label"], "searchChat", {"conversation_id": conv, "q": word, "limit": 20})
    rows = page.get("results") if st == 200 and isinstance(page, dict) else None
    return [str(r.get("id")) for r in rows if isinstance(r, dict)] if isinstance(rows, list) else None


async def _pins_read(rig, reader: Dict[str, Any], conv: str) -> Tuple[Optional[List[str]], Any]:
    """listChatPins (90-MY), as `reader`: (the pinned lines' ids, the whole answer); (None, answer) when unread."""
    st, page = await _tool(rig, reader["label"], "listChatPins", {"conversation_id": conv})
    pins = page.get("pins") if st == 200 and isinstance(page, dict) else None
    if not isinstance(pins, list):
        return None, page
    return [str((x.get("message") or {}).get("id")) for x in pins if isinstance(x, dict)], page


async def _org_row(rig, who: Dict[str, Any], oid: str) -> Optional[Dict[str, Any]]:
    """listMyOrgRooms (90-MY), as `who`: the organization's room as the list shows it; None when it is not listed."""
    st, page = await _tool(rig, who["label"], "listMyOrgRooms", {})
    rooms = page.get("rooms") if st == 200 and isinstance(page, dict) else None
    return next((r for r in rooms or [] if isinstance(r, dict) and str(r.get("org_id")) == str(oid)), None)


def _marked(line: Optional[Dict[str, Any]], by: str, reason: str) -> bool:
    """An erased line as a thread shows it: its words gone, a mark of who (the capacity), when and why."""
    mark = (line or {}).get("erased") if isinstance(line, dict) else None
    return (isinstance(mark, dict) and mark.get("by") == by and mark.get("reason") == reason and bool(mark.get("at"))
            and line.get("body") is None and line.get("deleted") is True)


async def _record_rows(rig, frame: str, actor_id: int, tool: str) -> Optional[List[Dict[str, Any]]]:
    """The tools' record on `frame` (security_audit_logs, read by the frame's admin): the rows of `tool` called by the
    developer `actor_id` in the last hour; None when unread."""
    st, page = await _rest(rig, "GET", f"/api/v1/admin/audit-logs?target_id=theprotocol_{tool}&actor_id={actor_id}"
                           f"&since_hours=1&limit=100", _ADMIN[frame])
    items = page.get("items") if st == 200 and isinstance(page, dict) else None
    return [i for i in items if isinstance(i, dict) and i.get("target_type") == "mcp_tool"] if isinstance(items, list) else None


async def _record_holds(rig, frame: str, actor_id: int, tool: str, conv: Optional[str], least: int,
                        words: List[str]) -> Dict[str, Any]:
    """The rows must be there first (at least `least`, naming the room where one is given), then hold none of the words:
    an empty read would otherwise pass for a clean one."""
    async def there():
        rows = await _record_rows(rig, frame, actor_id, tool)
        named = [r for r in rows or [] if conv is None or conv in json.dumps(r.get("details"), default=str)]
        return named if len(named) >= least else None
    rows = await _until(there, RECORD_S, every=2.0) or []
    return {"rows": len(rows), "least": least, "words_kept": [w for w in words if _holds(rows, w)],
            "ok": len(rows) >= least and not any(_holds(rows, w) for w in words)}


@federation_test(
    name="room_doors_erase",
    category="chat_federation",
    budget_sec=480.0,                 # two waits for the other registry, the record's reads, about 40 calls
    severity="high",
    requires=_REQUIRES,
    tags=["chat", "ourchat", "rooms", "cross_frame", "v0690", "90-MV", "90-ER"],
)
async def test_room_doors_erase(rig: FederationTestRig) -> AssertionResult:
    """A line erased for good: found by no door here or on the other registry, its mark kept, a card about units kept."""
    async def body(legs: _Legs, made, hooks, own) -> None:
        bases = await _frames(rig)
        people: List[Tuple[str, str]] = []
        left: List[str] = []
        org: List[str] = []
        try:
            owner = {"label": own[_A], **(await _person_of(rig, own[_A]))}
            far = {"label": own[_B], **(await _person_of(rig, own[_B]))}
            p = await _person(rig, _A, people)          # writes the line that is erased
            p2 = await _person(rig, _A, people)         # another member: answers it, and may not erase it
            room = await _open(rig, owner, "anyone", _title("erase"))
            if not legs.check("a_member_cannot_erase_anothers_line", room is not None, {"open": room}) or not room:
                return
            conv = room["conversation_id"]
            st_j = [(await _door(rig, w["label"], "join", c=conv))[0] for w in (p, p2)]
            st_l, link = await _door(rig, owner["label"], "make_link", {}, c=conv)
            link = link if isinstance(link, dict) else {}
            st_f, far_joined = await _door(rig, far["label"], "press_link",
                                           {"secret": link.get("secret") or "x" * 32, "host": link.get("host_registry")})
            copy = str((far_joined or {}).get("conversation_id") or "") if isinstance(far_joined, dict) else ""

            word, older, word3 = (f"{c}{uuid.uuid4().hex[:12]}" for c in "zyv")      # each in one line only
            st_m, mid = await _line(rig, p, conv, f"{_TAG} a line that will be erased: {older}")
            st_e, _ = await _door(rig, p["label"], "edit", {"body": f"{_TAG} a line that will be erased: {word}"},
                                  c=conv, m=mid or "none")
            first = next((x for x in await _thread(rig, owner, conv) or [] if str(x.get("id")) == str(mid)), None) or {}
            seq = first.get("seq")
            st_r, rid = await _line(rig, p2, conv, f"{_TAG} an answer to it", reply_to=mid)
            st_pin, _ = await _door(rig, owner["label"], "pin", c=conv, m=mid or "none")
            st_x3, mid3 = await _line(rig, p2, conv, f"{_TAG} a line the room's owner erases {word3}")

            # what each door finds before the erase: the probe must find the word where it is
            st_h0, hist0 = await _door(rig, owner["label"], "history", c=conv, m=mid or "none")
            found0 = await _searched(rig, owner, conv, word)
            pins0, _ = await _pins_read(rig, owner, conv)

            async def copy_line():
                lines = await _thread(rig, far, copy) if copy else None
                return next((x for x in lines or [] if seq is not None and x.get("host_seq") == seq
                             and _holds(x.get("body"), word)), None)
            there0 = await _until(copy_line, ERASE_S, every=2.0)
            far_found0 = await _searched(rig, far, copy, word) if copy else None
            before = {"join": st_j, "make_link": st_l, "press_at_home": st_f, "copy": bool(copy), "line": st_m,
                      "edit": st_e, "answer": st_r, "pin": st_pin, "history": st_h0,
                      "history_holds_the_older_text": _holds(hist0, older), "search_here": found0, "pins": pins0,
                      "on_the_copy": bool(there0), "search_there": far_found0}
            seen = (st_m == 201 and st_e == 200 and st_r == 201 and st_pin == 200 and st_x3 == 201 and seq is not None
                    and st_h0 == 200 and _holds(hist0, older) and found0 == [mid] and pins0 == [mid] and bool(there0)
                    and far_found0 is not None and len(far_found0) == 1)

            # 1. a member may not erase another's line; it keeps its words
            st_n, by_p2 = await _door(rig, p2["label"], "erase", {"reason": "insult"}, c=conv, m=mid or "none")
            kept = next((x for x in await _thread(rig, owner, conv) or [] if str(x.get("id")) == str(mid)), None)
            legs.check("a_member_cannot_erase_anothers_line",
                       seen and _refused_with(st_n, by_p2, 403, NOT_YOURS) and _holds((kept or {}).get("body"), word),
                       {"before": before, "by_another_member": [st_n, _said(by_p2)], "kept": _holds(kept, word)})

            # 2. a card about units is not erased, by its author or by the room's owner, and reads as it was
            card = {"v": 1, "type": "pay.request", "data": {"amount": "0.01", "currency": CARD_CURRENCY}}
            st_c, cid = await _line(rig, p, conv, "", card=card)
            st_ca, by_author = await _door(rig, p["label"], "erase", {"reason": "mistake"}, c=conv, m=cid or "none")
            st_co, by_owner = await _door(rig, owner["label"], "erase", {"reason": "other"}, c=conv, m=cid or "none")
            card_now = next((x for x in await _thread(rig, owner, conv) or [] if str(x.get("id")) == str(cid)), None) or {}
            legs.check("a_card_about_units_stays",
                       st_c == 201 and _refused_with(st_ca, by_author, 409, OTHER_CARD)
                       and _refused_with(st_co, by_owner, 409, OTHER_CARD)
                       and (card_now.get("card") or {}).get("type") == "pay.request"
                       and (card_now.get("card") or {}).get("data", {}).get("amount") in ("0.01", 0.01)
                       and not card_now.get("erased"),
                       {"card": st_c, "by_its_author": [st_ca, _said(by_author)], "by_the_owner": [st_co, _said(by_owner)],
                        "reads": {k: card_now.get(k) for k in ("kind", "deleted", "erased")}})

            # 3. the erase: the line keeps its place and author, the words go, a mark says who, when and why
            st_x, erased = await _door(rig, p["label"], "erase", {"reason": "personal_data"}, c=conv, m=mid or "none")
            said = (erased or {}).get("message") if isinstance(erased, dict) else None
            copies = (erased or {}).get("copies") if isinstance(erased, dict) else None
            st_xo, by_room_owner = await _door(rig, owner["label"], "erase", {"reason": "insult"}, c=conv, m=mid3 or "none")
            lines = await _thread(rig, p2, conv) or []
            line = next((x for x in lines if str(x.get("id")) == str(mid)), None)
            line3 = next((x for x in lines if str(x.get("id")) == str(mid3)), None)
            legs.check("an_erased_line_keeps_its_place_and_its_mark",
                       seen and st_x == 200 and _marked(said, "author", "personal_data") and _marked(line, "author", "personal_data")
                       and (line or {}).get("seq") == seq and (line or {}).get("sender_id") == first.get("sender_id")
                       and isinstance(copies, list) and len(copies) == 1 and _origin(copies[0].get("registry")) == bases[_B]
                       and st_xo == 200 and _marked(line3, "owner", "insult"),
                       {"erase": st_x, "answer_mark": (said or {}).get("erased"), "read_mark": (line or {}).get("erased"),
                        "place": [(line or {}).get("seq"), seq], "copies": copies, "by_the_room_owner": st_xo,
                        "owner_mark": (line3 or {}).get("erased")})

            # 4. here: no door finds the word; the answer to it stands and shows the mark where its words were
            answer = next((x for x in lines if str(x.get("id")) == str(rid)), None)
            st_h1, hist1 = await _door(rig, owner["label"], "history", c=conv, m=mid or "none")
            found1 = await _searched(rig, owner, conv, word)
            pins1, pins_doc = await _pins_read(rig, owner, conv)
            owners_view = await _thread(rig, owner, conv)
            legs.check("the_word_is_found_by_no_door_here",
                       seen and st_x == 200 and lines and owners_view is not None
                       and not any(_holds(v, w) for v in (lines, owners_view) for w in (word, older, word3))
                       and (answer or {}).get("reply_to") == mid and bool((answer or {}).get("body"))
                       and st_h1 == 200 and not _holds(hist1, word) and not _holds(hist1, older)
                       and found1 == [] and pins1 == [] and not _holds(pins_doc, word),
                       {"thread": not _holds(owners_view, word), "answer": {k: (answer or {}).get(k) for k in ("reply_to", "deleted")},
                        "history": [st_h1, _holds(hist1, word) or _holds(hist1, older)], "search": found1, "pins": pins1})

            # 5. there: the copy on the other registry gets the mark, never the words; its search finds nothing
            async def copy_erased():
                lines_b = await _thread(rig, far, copy) if copy else None
                hit = next((x for x in lines_b or [] if x.get("host_seq") == seq), None)
                return (lines_b, hit) if hit is not None and hit.get("erased") else None
            got = await _until(copy_erased, ERASE_S, every=2.0)
            lines_b, hit = got if got else (None, None)
            far_found1 = await _searched(rig, far, copy, word) if copy else None
            st_h2, hist2 = await _door(rig, owner["label"], "history", c=conv, m=mid or "none")
            stands = ((hist2 or {}).get("erased") or {}).get("copies") if isinstance(hist2, dict) else None
            legs.check("the_word_is_found_by_no_door_there",
                       seen and bool(got) and (hit or {}).get("body") is None and ((hit or {}).get("erased") or {}).get("reason") == "personal_data"
                       and not _holds(lines_b, word) and not _holds(lines_b, older) and far_found1 == []
                       and st_h2 == 200 and isinstance(stands, list) and [c.get("state") for c in stands] == ["erased"],
                       {"copy_mark": (hit or {}).get("erased"), "copy_holds": _holds(lines_b, word) if lines_b else None,
                        "search_there": far_found1, "host_reads_the_copy": stands})

            # 6. a second erase changes nothing: refused, the mark as it was
            st_x2, again = await _door(rig, p["label"], "erase", {"reason": "secret"}, c=conv, m=mid or "none")
            after = next((x for x in await _thread(rig, owner, conv) or [] if str(x.get("id")) == str(mid)), None)
            legs.check("a_second_erase_changes_nothing",
                       st_x == 200 and _refused_with(st_x2, again, 409, ERASED_ALREADY)
                       and (after or {}).get("erased") == (line or {}).get("erased") and (line or {}).get("erased"),
                       {"again": [st_x2, _said(again)], "mark_then": (line or {}).get("erased"), "mark_now": (after or {}).get("erased")})

            # 7. the room of the flow's own organization: its last line leaves the list of the organization's rooms
            made_org, refused = await _call(rig, owner["label"], "createOrganization", {
                "name": _title("erase org"), "description": "federation suite 90-MV: the last line of an organization's room"})
            oid = made_org.get("id") or made_org.get("organization_id") if isinstance(made_org, dict) and not refused else None
            if oid:
                org.append(str(oid))
            st_or, org_room = await _door(rig, owner["label"], "org_room", {}, org=str(oid)) if oid else (0, None)
            oconv = str((org_room or {}).get("conversation_id") or "") if isinstance(org_room, dict) else ""
            word2 = f"x{uuid.uuid4().hex[:12]}"
            st_o2, mid2 = await _line(rig, owner, oconv, f"{_TAG} the organization's last line {word2}") if oconv else (0, None)
            row0 = await _org_row(rig, owner, str(oid)) if oid else None
            st_ox, _ = await _door(rig, owner["label"], "erase", {"reason": "secret"}, c=oconv, m=mid2 or "none") if mid2 else (0, None)
            row1 = await _org_row(rig, owner, str(oid)) if oid else None
            legs.check("the_last_line_of_an_organizations_room_leaves_its_list",
                       bool(oid) and st_or == 201 and st_o2 == 201 and _holds((row0 or {}).get("last_preview"), word2)
                       and st_ox == 200 and row1 is not None and not _holds(row1, word2),
                       {"organization": bool(oid), "room": st_or, "line": st_o2,
                        "listed_before": _holds((row0 or {}).get("last_preview"), word2), "erase": st_ox,
                        "listed_after": None if row1 is None else _holds(row1, word2)})

            # 8. the tools' record: the calls are there (the tool, the room), and none keeps a word of the lines
            rec = {"searchChat here": await _record_holds(rig, _A, owner["id"], "searchChat", conv, 2, [word, older]),
                   "listChatPins": await _record_holds(rig, _A, owner["id"], "listChatPins", conv, 2, [word, older]),
                   "changeChatMessage": await _record_holds(rig, _A, p["id"], "changeChatMessage", conv, 3, [word, older]),
                   "changeChatMessage, the owner": await _record_holds(rig, _A, owner["id"], "changeChatMessage", conv, 2,
                                                                       [word, older, word3]),
                   "listMyOrgRooms": await _record_holds(rig, _A, owner["id"], "listMyOrgRooms", None, 2, [word2]),
                   "searchChat there": await _record_holds(rig, _B, far["id"], "searchChat", copy or None, 2, [word, older])}
            legs.check("the_tools_record_keeps_no_word", seen and all(v["ok"] for v in rec.values()), rec)
        finally:
            for oid in org:                        # before the owner asks for its own deletion, which an open organization holds up
                st, _ = await _api(rig, owner["label"], "DELETE", f"/api/v1/organizations/{oid}", None)
                if st != 200:
                    left.append(f"organization {oid} on {_A}: delete answered {st}")
            await _retire(rig, people, left)
            if left:
                legs.evidence["people_left"] = left

    return await _run(rig, ERASE_LEGS, "a line erased for good is found by no door here or there, keeps its mark, and a card "
                                       "about units stays", body, owners=True)
