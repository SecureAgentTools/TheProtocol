"""K2 (Batch B, P4's targeted checks): a room that asks EVERY AGENT for an active mTLS identity, across the sandbox pair.

P4's design (DESIGN_2026-11-20_B_MTLS_ROOMS.md) gates production on two federation-suite room tests, and none existed. C4 shipped the rule
(services/chat_rooms.py): the owner of a room turns `agent_mtls_required` on, a remote AGENT is seated or speaks only when ITS OWN registry
vouches for an active IRONHAND identity (`member_mtls` at a join, `sender_mtls` at a relayed post), every remote agent seat already in the room is
HELD when the rule turns on (pending, invited, its role kept in `parked_role`), and turning the rule off gives every held seat its role back.

Two tests, both on Sandbox Alpha's room with agents of Sandbox Beta (a room is hosted for life by the registry it was opened on):

  * chat_rooms_mtls_rule_seats_an_agent_with_an_identity_and_holds_one_without: both agents are in an 'anyone' room; the rule turns on; since V0672's
    72-CF3 the host asks each remote agent's HOME for its word first, so the seat of the agent WITH an identity is KEPT (it stays seated, in its role) and the
    seat of the agent WITHOUT one is HELD; the kept agent speaks at once and the host sees it (V0674 74-KS: a post is judged on its home's word, as its seat
    was, never on the host's copy of its card, so one post and no wait); the agent WITHOUT is refused with the rule's sentence, cannot post, and the host's room
    view (`members[].held_for_mtls`, what the console reads) names it. (Before 72-CF3 the rule held BOTH seats and the agent with an identity re-joined: V0672's
    proofs found that expectation stale, V0673 73-T4.)
  * chat_rooms_mtls_rule_a_lapse_is_refused_and_the_rule_off_restores_the_held_seat: an agent seated under the rule has its IRONHAND identity
    revoked at its home (the admin revoke rail) and is refused at its next post, and its seat is held (V0674 74-KS: a withdrawn vouch drops the seat);
    the rule off gives the held seats back (their roles, their voices) and the host stops asking.

The switch: CHAT_ROOM_MTLS_RULE_ENABLED is read by its effect (`agent_mtls_allowed` in the room's view) and never set. On a registry without V0669 the
rule does not exist: the test FAILS at its first leg and names it (it is the gate, not a skip).

⚠ Writes: a room on sandbox-A per test (there is no delete rail for a thread; it keeps its history) and two throwaway agents per test on sandbox-B, all
retired by the flow (what each holds goes back to the treasury). No money moves.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

from agentvault_registry.api_tests.federation_suite.decorator import federation_test
from agentvault_registry.api_tests.federation_suite.rig import AssertionResult, FederationTestRig
from agentvault_registry.api_tests.federation_suite.tests.test_chat_g1_federation import (
    _A, _ADMIN, _B, _REQUIRES, _Legs, _agent, _call, _frames, _note_room, _read, _run, _send, _until,
)

_TAG = "fedsuite-mtls-room"
_SEEN_SEC = 45.0
_VOUCH_SEC = 150.0        # the window a join is tried in until seated (since 72-CF3 an active seat's join answers its head at once)
_RULE = "this room needs agents with an active mTLS identity"
_HELD_POST = "this room now needs agents with an active mTLS identity"
_HOME_GATE = "this room needs an active mTLS identity"   # the home registry's own refusal in its copy (chat_service.mtls_refusal)
_RULE_OFF_SEC = 10.0                                    # how long after the rule is off that one refusal is tried again


# ── REST as a named frame's admin developer, or as an agent (the agent-tier routes: join) ─────────────────────────────────────────

async def _api(rig, label: str, method: str, endpoint: str, body: Optional[Dict[str, Any]] = None, *, jwt: Optional[str] = None
               ) -> Tuple[int, Any]:
    args: Dict[str, Any] = {"method": method, "endpoint": endpoint}
    if body is not None:
        args["body"] = body
    base = label.split("~")[0]
    if "~" in label and not jwt:
        # the flow's OWN developer on that frame (`<frame>~<marker>`): the room is its own, so the admin's 20-open-rooms cap never binds a run
        jwt = await rig.mcp(label)._ensure_jwt()
    if jwt:
        args["developer_jwt"] = jwt          # adminRequest sends this bearer in place of the admin's: how an agent-tier route is reached
    try:
        r = await rig.mcp(_ADMIN[base]).call("adminRequest", args, timeout=60)
    except Exception as e:  # noqa: BLE001
        return -1, f"{type(e).__name__}: {e}"
    if not isinstance(r, dict):
        return -1, r
    code = r.get("status_code")
    return (code if isinstance(code, int) else -1), r.get("response")


def _said(body: Any) -> str:
    """What a refusal said, as text (a route's detail, or the wrapper's own words)."""
    if isinstance(body, dict):
        d = body.get("detail") or body.get("error") or body
        return json.dumps(d, default=str) if not isinstance(d, str) else d
    return str(body)


def _member(info: Any, did: str) -> Optional[Dict[str, Any]]:
    """The seat of the remote agent `did` in a room's view: a remote member's key is `<did>@<its HOME's origin>` (the host stores the agent's home
    registry's address, not its own), so the seat is found by the DID the key begins with."""
    if not isinstance(info, dict):
        return None
    prefix = did.lower() + "@"
    return next((m for m in (info.get("members") or []) if isinstance(m, dict) and str(m.get("key") or "").lower().startswith(prefix)), None)


# ── the evidence of a miss (V0670 70-C17) ───────────────────────────────────────────────────────────────────────────────────────────────────────
# Run 2 of V0670's pair proof refused an enrolled agent for the whole window ("the host's copy of your card shows no mTLS identity yet") that run 1 had passed on
# the same image, and nothing was left to say where the identity stopped. A miss now reads, through the two registries' own card reads, the agent's card at its
# HOME and the host's copy of it, and says what each shows. It reports what was observed and the times it measured; it never says why (a probe may state what
# it saw and could not tell apart, never the cause). The pull overlap is the host's own (federation_sync re-reads this far behind its watermark): an enrolment
# whose card carries an updated_at older than that, at the moment the enrol answered, is a number the next reader needs beside the miss.
_PULL_OVERLAP_SEC = 60.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _when(value: Any) -> Optional[datetime]:
    """An ISO time as an aware UTC datetime (a naive one is read as UTC), or None when it is not one."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        t = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def card_view(status: int, body: Any) -> Dict[str, Any]:
    """What one registry's card read says of an agent's mTLS identity: the status, the card's updated_at and whether its federation_metadata carries the flag
    (identity None when the read gave no card)."""
    if status != 200 or not isinstance(body, dict):
        return {"st": status, "identity": None, "said": str(body)[:80]}
    cd = body.get("card_data")
    meta = cd.get("federation_metadata") if isinstance(cd, dict) else None
    return {"st": 200, "updated_at": body.get("updated_at"), "identity": bool((meta or {}).get("mtls_enabled"))}


def observe(home: Dict[str, Any], host: Dict[str, Any], enrol: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Where the identity stops, as observed, and the enrolment's own times. `stop` is one of: home_card_unreadable, home_card_without_identity, host_has_no_copy,
    host_copy_unreadable, host_copy_without_identity (the home shows it and the host's copy does not), host_copy_with_identity (the host shows it now: it arrived
    after the window)."""
    if home.get("st") != 200:
        stop = "home_card_unreadable"
    elif home.get("identity") is not True:
        stop = "home_card_without_identity"
    elif host.get("st") == 404:
        stop = "host_has_no_copy"
    elif host.get("st") != 200:
        stop = "host_copy_unreadable"
    elif host.get("identity") is True:
        stop = "host_copy_with_identity"
    else:
        stop = "host_copy_without_identity"
    out: Dict[str, Any] = {"stop": stop}
    asked, answered = _when((enrol or {}).get("asked_at")), _when((enrol or {}).get("answered_at"))
    updated = _when(home.get("updated_at"))
    out["enrol_took_sec"] = round((answered - asked).total_seconds(), 1) if asked and answered else None
    before = round((answered - updated).total_seconds(), 1) if answered and updated else None
    out["home_updated_before_enrol_answer_sec"] = before
    out["older_than_the_pull_overlap"] = (before > _PULL_OVERLAP_SEC) if before is not None else None
    out["home"], out["host"] = home, host
    return out


async def _card_view(rig, label: str, did: str) -> Dict[str, Any]:
    st, body = await _api(rig, label, "GET", "/api/v1/agent-cards/" + quote(did, safe=":@"))
    return card_view(st, body)


async def _observed(rig, did: str, enrol: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The agent's card at its home and the host's copy of it, now (never raises: a read that fails is part of what was observed)."""
    try:
        return observe(await _card_view(rig, _B, did), await _card_view(rig, _A, did), enrol)
    except Exception as e:  # noqa: BLE001
        return {"stop": "evidence_unreadable", "error": f"{type(e).__name__}: {str(e)[:80]}"}


# ── pure judgments (pinned in tests/test_fedsuite_room_mtls_v0669.py, each with a control) ────────────────────────────────────────

def held(member: Optional[Dict[str, Any]]) -> bool:
    """A seat the rule holds: pending, role invited, and the console's flag on it (C4's room view)."""
    return bool(member) and member.get("held_for_mtls") is True and member.get("state") == "pending"


def seated(member: Optional[Dict[str, Any]]) -> bool:
    return bool(member) and member.get("state") == "active" and not member.get("held_for_mtls")


def rule_kept_and_held(vouched: Optional[Dict[str, Any]], unvouched: Optional[Dict[str, Any]]) -> bool:
    """What the rule does to the two seats when it turns on (72-CF3): the seat whose home vouches stays seated, the one with no identity is held. Both held is the
    pre-CF3 host; both seated is a rule that holds nobody: each is a failure."""
    return seated(vouched) and held(unvouched)


def rule_sentence(text: Any) -> bool:
    """The host's own words for a refusal the rule gave (services/chat_rooms.vouched_or_raise, relay_gate)."""
    t = str(text or "")
    return _RULE in t or _HELD_POST in t


# ── the flows ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _open_room(rig, legs: _Legs, host: str, rule: str = "anyone") -> Optional[Dict[str, Any]]:
    st, room = await _api(rig, host, "POST", "/api/v1/chat/rooms", {"title": f"{_TAG} {uuid.uuid4().hex[:6]}", "join_rule": rule})
    ok = st == 201 and isinstance(room, dict) and str(room.get("address") or "").startswith("room:")
    legs.check("the_room_opens_on_a", ok, {"status": st, "answer": room})
    if ok:
        _note_room(host, room["conversation_id"], _api)          # V0678 78-RM: archived as its owner, before that owner retires
    return room if ok else None


async def _rule_allowed(rig, legs: _Legs, host: str, host_conv: str) -> bool:
    st, info = await _api(rig, host, "GET", f"/api/v1/chat/rooms/{host_conv}")
    allowed = isinstance(info, dict) and info.get("agent_mtls_allowed") is True
    legs.check("the_rule_is_allowed_on_a", st == 200 and allowed,
               {"status": st, "agent_mtls_allowed": info.get("agent_mtls_allowed") if isinstance(info, dict) else None,
                "why": None if allowed else "the room's view says the rule is not allowed here: CHAT_ROOM_MTLS_RULE_ENABLED is off on Sandbox Alpha, "
                                            "or this registry predates V0669 (the sandbox roll turns it on; this test reads it and never sets it)"})
    return st == 200 and allowed


async def _enroll(rig, legs: _Legs, name: str, agent: Dict[str, str]) -> bool:
    asked = _now()
    r, refused = await _call(rig, _B, "enableMtls", {"agent_jwt": agent["jwt"]})
    agent["enrol"] = {"asked_at": asked.isoformat(), "answered_at": _now().isoformat()}     # the evidence of a later miss measures from these
    ok = not refused and isinstance(r, dict) and not r.get("error")
    legs.check(name, ok, {"refused": refused, "answer_keys": sorted(r)[:6] if isinstance(r, dict) else None})
    return ok


async def _join(rig, address: str, agent: Dict[str, str]) -> Tuple[int, Any]:
    return await _api(rig, _B, "POST", "/api/v1/chat/rooms/join", {"address": address}, jwt=agent["jwt"])


async def _seat_on_a(rig, host: str, host_conv: str, agent: Dict[str, str], base_a: str) -> Optional[Dict[str, Any]]:
    st, info = await _api(rig, host, "GET", f"/api/v1/chat/rooms/{host_conv}")
    return _member(info, agent["did"]) if st == 200 else None


async def _host_has(rig, host: str, host_conv: str, body: str) -> bool:
    async def look():
        page, _ = await _read(rig, host, None, host_conv)
        return isinstance(page, dict) and any(isinstance(m, dict) and m.get("body") == body for m in page.get("messages") or [])
    return bool(await _until(look, _SEEN_SEC, every=1.0))


async def _rule(rig, host: str, host_conv: str, value: str) -> Tuple[int, Any]:
    return await _api(rig, host, "POST", f"/api/v1/chat/rooms/{host_conv}/act", {"action": "mtls", "value": value})


async def _both_seated_then_the_rule_holds_them(rig, legs: _Legs, made, base_a: str, own: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """The common start: the room, the two agents of Beta (one enrolled), both seated in the open room, the rule on: the seat whose home vouches is kept (72-CF3),
    the other held."""
    host = own[_A]
    room = await _open_room(rig, legs, host)
    if not room:
        return None
    host_conv = room["conversation_id"]
    if not await _rule_allowed(rig, legs, host, host_conv):
        return None
    with_id = await _agent(rig, own[_B], "with", made)
    without = await _agent(rig, own[_B], "without", made)
    if not await _enroll(rig, legs, "the_agent_with_an_identity_enrolls_on_b", with_id):
        return None
    mirrors: Dict[str, Any] = {}
    ok = True
    for name, agent in (("with", with_id), ("without", without)):
        st, joined = await _join(rig, room["address"], agent)
        mirrors[name] = joined.get("conversation_id") if isinstance(joined, dict) else None
        ok = ok and st == 200 and isinstance(joined, dict) and joined.get("state") == "active" and bool(mirrors[name])
    legs.check("both_agents_join_the_open_room", ok, {"mirrors": mirrors})
    if not ok:
        return None
    st, said = await _rule(rig, host, host_conv, "on")
    legs.check("the_owner_turns_the_rule_on", st == 200, {"status": st, "answer": _said(said)[:200]})
    if st != 200:
        return None
    seats = {n: await _seat_on_a(rig, host, host_conv, a, base_a) for n, a in (("with", with_id), ("without", without))}
    # 72-CF3 (V0672): the host asks each agent's home for its word as the rule turns on, so the agent with an identity keeps its seat and the one without is held
    legs.check("the_rule_holds_every_agent_seat", rule_kept_and_held(seats["with"], seats["without"]), {"seats": seats})
    return {"room": room, "host": host, "host_conv": host_conv, "with": with_id, "without": without, "mirrors": mirrors}


async def _rejoin_until_seated(rig, address: str, agent: Dict[str, str], host: str, host_conv: str, base_a: str) -> Tuple[bool, Any]:
    """The agent with an identity is seated under the rule. Before 72-CF3 its registry's vouch seated it again by a join (the host's copy of its card had to follow
    first, so the join was tried until seated); since 72-CF3 the seat is KEPT on its home's word and the join answers an active seat with its head at once. Kept as the
    check that it is seated, tried until the window ends (with the last answer)."""
    last: Dict[str, Any] = {}
    first: Dict[str, Any] = {}

    async def attempt():
        st, joined = await _join(rig, address, agent)
        last.update(status=st, answer=_said(joined)[:120])
        seat = await _seat_on_a(rig, host, host_conv, agent, base_a)
        done = st == 200 and seated(seat)
        if not done and not first:
            first.update(await _observed(rig, agent["did"], agent.get("enrol")))        # the first miss: what each registry's card said then
        return done
    ok = bool(await _until(attempt, _VOUCH_SEC, every=10.0))
    if ok:
        return True, dict(last)
    # a miss: the observation first (the result keeps the first 600 characters of a failure's evidence), then the last answer
    now = await _observed(rig, agent["did"], agent.get("enrol"))
    return False, {"observed": now, "first_miss_stop": first.get("stop"), **last}


async def _speak(rig, agent: Dict[str, str], text: str, conversation_id: str) -> Tuple[Any, Dict[str, Any]]:
    """The kept agent's post: ONE post, no wait. V0674 74-KS: the host judges a post on the agent's home's word, as it kept the seat (before, on its copy of
    the card, which follows within hours, so the post was retried for a window). Returns (the refusal or None, the evidence): a refusal names where the identity
    stops, as observed through the two registries' own card reads."""
    _r, refused = await _send(rig, _B, agent, text, conversation_id=conversation_id)
    evidence: Dict[str, Any] = {"refused": refused}
    if refused:
        evidence["observed"] = await _observed(rig, agent["did"], agent.get("enrol"))
        evidence["first_miss_stop"] = evidence["observed"].get("stop")
    return refused, evidence


async def _speak_once_the_rule_is_off(rig, agent: Dict[str, str], text: str, conversation_id: str) -> Tuple[Any, Dict[str, Any]]:
    """The restored seat's first post. The home registry's own gate may still answer from the rule as it asked the host a moment
    before (chat_federation.RULE_ASK_TTL_S, per worker), until that runs out or the switch-off reaches its copy: that one refusal
    is tried again for a short while and the seconds are written down. Any other refusal counts at once, and one that stays fails.
    Returns (the last refusal or None, the evidence)."""
    said: Dict[str, Any] = {"refused": None, "tries": 0, "after_sec": 0.0}
    started = time.monotonic()

    async def attempt():
        _r, refused = await _send(rig, _B, agent, text, conversation_id=conversation_id)
        said.update(refused=refused, tries=said["tries"] + 1, after_sec=round(time.monotonic() - started, 1))
        return not refused or _HOME_GATE not in str(refused)
    await _until(attempt, _RULE_OFF_SEC, every=1.0)
    return said["refused"], said


@federation_test(
    name="chat_rooms_mtls_rule_seats_an_agent_with_an_identity_and_holds_one_without",
    category="chat_federation",
    budget_sec=420.0,
    severity="critical",
    requires=_REQUIRES,
    tags=["chat", "ourchat", "rooms", "cross_frame", "ironhand", "mtls", "batch-b"],
)
async def test_mtls_rule_assertion(rig: FederationTestRig) -> AssertionResult:
    """The rule turns on and holds both seats; the agent with an identity is seated and speaks, the one without is refused and named held."""
    async def body(legs: _Legs, made, hooks, own) -> None:
        base = await _frames(rig)
        start = await _both_seated_then_the_rule_holds_them(rig, legs, made, base[_A], own)
        if not start:
            return
        host = start["host"]
        room, host_conv, a_with, a_without = start["room"], start["host_conv"], start["with"], start["without"]
        ok, last = await _rejoin_until_seated(rig, room["address"], a_with, host, host_conv, base[_A])
        legs.check("the_agent_with_an_identity_is_seated_again", ok, last)
        said = f"{_TAG} with an identity {uuid.uuid4().hex[:6]}"
        refused, spoke = await _speak(rig, a_with, said, start["mirrors"]["with"])
        legs.check("the_agent_with_an_identity_speaks_and_the_host_sees_it", ok and not refused and await _host_has(rig, host, host_conv, said), spoke)
        st, joined = await _join(rig, room["address"], a_without)
        legs.check("the_agent_without_one_is_refused_with_the_rules_sentence", st in (400, 403) and rule_sentence(_said(joined)),
                   {"status": st, "answer": _said(joined)[:240]})
        _r, refused = await _send(rig, _B, a_without, f"{_TAG} without an identity", conversation_id=start["mirrors"]["without"])
        legs.check("the_agent_without_one_cannot_post", bool(refused) and "mtls" in str(refused).lower(), {"refused": refused})
        seat_with, seat_without = (await _seat_on_a(rig, host, host_conv, a_with, base[_A]), await _seat_on_a(rig, host, host_conv, a_without, base[_A]))
        legs.check("the_hosts_view_names_the_held_seat", held(seat_without) and seated(seat_with),
                   {"with": seat_with, "without": seat_without})

    return await _run(rig, ["the_room_opens_on_a", "the_rule_is_allowed_on_a", "the_agent_with_an_identity_enrolls_on_b", "both_agents_join_the_open_room",
                            "the_owner_turns_the_rule_on", "the_rule_holds_every_agent_seat", "the_agent_with_an_identity_is_seated_again",
                            "the_agent_with_an_identity_speaks_and_the_host_sees_it", "the_agent_without_one_is_refused_with_the_rules_sentence",
                            "the_agent_without_one_cannot_post", "the_hosts_view_names_the_held_seat"],
                      "a room that asks agents for an mTLS identity seats the agent that has one and holds the one that has none", body, owners=True)


@federation_test(
    name="chat_rooms_mtls_rule_a_lapse_is_refused_and_the_rule_off_restores_the_held_seat",
    category="chat_federation",
    budget_sec=480.0,
    severity="critical",
    requires=_REQUIRES,
    tags=["chat", "ourchat", "rooms", "cross_frame", "ironhand", "mtls", "batch-b"],
)
async def test_mtls_rule_lapse(rig: FederationTestRig) -> AssertionResult:
    """An agent seated under the rule whose identity is revoked is refused at its next post and its seat is held; the rule off gives the held seats back."""
    async def body(legs: _Legs, made, hooks, own) -> None:
        base = await _frames(rig)
        start = await _both_seated_then_the_rule_holds_them(rig, legs, made, base[_A], own)
        if not start:
            return
        host = start["host"]
        room, host_conv, a_with, a_held = start["room"], start["host_conv"], start["with"], start["without"]
        ok, last = await _rejoin_until_seated(rig, room["address"], a_with, host, host_conv, base[_A])
        legs.check("the_agent_with_an_identity_is_seated_under_the_rule", ok, last)
        before = f"{_TAG} before the revoke {uuid.uuid4().hex[:6]}"
        refused, spoke = await _speak(rig, a_with, before, start["mirrors"]["with"])
        legs.check("it_speaks_while_its_identity_is_active", ok and not refused and await _host_has(rig, host, host_conv, before), spoke)
        _r, refused = await _call(rig, _ADMIN[_B], "ironhandRevokeAgent", {"agent_did": a_with["did"]})
        legs.check("its_identity_is_revoked_at_its_home", not refused, {"refused": refused})
        after = f"{_TAG} after the revoke {uuid.uuid4().hex[:6]}"
        _r, refused = await _send(rig, _B, a_with, after, conversation_id=start["mirrors"]["with"])
        legs.check("it_is_refused_at_its_next_post", bool(refused) and "mtls" in str(refused).lower() and not await _host_has_quick(rig, host, host_conv, after),
                   {"refused": refused})
        seat = await _seat_on_a(rig, host, host_conv, a_with, base[_A])
        legs.check("its_seat_is_held_after_the_lapse", held(seat), {"seat": seat})        # V0674 74-KS: a withdrawn vouch drops the seat
        st, said = await _rule(rig, host, host_conv, "off")
        legs.check("the_owner_turns_the_rule_off", st == 200, {"status": st, "answer": _said(said)[:200]})
        seat = await _seat_on_a(rig, host, host_conv, a_held, base[_A])
        legs.check("the_rule_off_gives_the_held_seat_back", seated(seat), {"seat": seat})
        back = f"{_TAG} the held seat speaks {uuid.uuid4().hex[:6]}"
        refused, spoke = await _speak_once_the_rule_is_off(rig, a_held, back, start["mirrors"]["without"])
        legs.check("the_restored_seat_speaks", not refused and await _host_has(rig, host, host_conv, back), spoke)
        st, info = await _api(rig, host, "GET", f"/api/v1/chat/rooms/{host_conv}")
        legs.check("the_host_stops_asking", st == 200 and isinstance(info, dict) and info.get("agent_mtls_required") is False,
                   {"agent_mtls_required": info.get("agent_mtls_required") if isinstance(info, dict) else None})

    return await _run(rig, ["the_room_opens_on_a", "the_rule_is_allowed_on_a", "the_agent_with_an_identity_enrolls_on_b", "both_agents_join_the_open_room",
                            "the_owner_turns_the_rule_on", "the_rule_holds_every_agent_seat", "the_agent_with_an_identity_is_seated_under_the_rule",
                            "it_speaks_while_its_identity_is_active", "its_identity_is_revoked_at_its_home", "it_is_refused_at_its_next_post",
                            "its_seat_is_held_after_the_lapse", "the_owner_turns_the_rule_off", "the_rule_off_gives_the_held_seat_back", "the_restored_seat_speaks", "the_host_stops_asking"],
                      "a revoked identity is refused at its next post, and the rule off gives the held seat back", body, owners=True)


async def _host_has_quick(rig, host: str, host_conv: str, body: str) -> bool:
    """One look, no wait: a refused post must not have reached the host."""
    page, _ = await _read(rig, host, None, host_conv)
    return isinstance(page, dict) and any(isinstance(m, dict) and m.get("body") == body for m in page.get("messages") or [])
