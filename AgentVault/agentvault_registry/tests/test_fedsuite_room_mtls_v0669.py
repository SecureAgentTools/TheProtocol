"""V0669 K2 (Guild gwo_946dfa9db0cf4e151b635ea9): the federation-suite tests of a room that asks every agent for an active mTLS identity
(federation_suite/tests/test_chat_rooms_mtls_rule_federation.py): the assertion (seated with an identity, held without) and the lapse (revoked,
then refused; the rule off, the held seat restored).

They run on the sandbox pair once the sandbox runs V0669 (session-release says when). Here: the judgments, and both flows against a scripted pair that
keeps the host's rules as C4 wrote them (services/chat_rooms.py): the rule holds every remote agent seat, a join carries its home's word, a relayed post
carries it too, a held seat's post has its own sentence, the rule off gives the seats back. Each test has its controls: a host that does NOT enforce
what the test asserts must make it FAIL (a revoked agent that still posts, a held seat that is not restored, a rule that holds nobody, an agent with no
identity that is seated). RED before: the module did not exist; on V0668's sandbox the rule is not allowed and the flow FAILS at its first leg, naming the
switch (pinned below).

V0673 73-T4 (V0672's proof findings): since 72-CF3 the host ASKS each remote agent's home for its word when the rule turns on: a seat whose home vouches KEEPS its seat
and its role, one whose home does not is held. The scripted host below keeps that (a control that holds the vouched seat too now FAILS the assertion), and the kept
seat posts only once the host's COPY of its card follows its home's (a post before then is refused with the copy's sentence and was not sent): the flows retry that
post inside the window, and a miss names where the identity stops, as the join's did before.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.api_tests.federation_suite import throwaways
from agentvault_registry.api_tests.federation_suite.tests import test_chat_g1_federation as g1
from agentvault_registry.api_tests.federation_suite.tests import test_chat_rooms_mtls_rule_federation as K

BASE = {"sandbox-A": "https://alpha.test", "sandbox-B": "https://beta.test"}
RULE = "this room needs agents with an active mTLS identity: your registry says yours is not active"
# a host before V0674 (74-KS) refused a kept seat's post in its copy's words; the scripted pair's "stale" host still does, so the flow's miss is pinned
MIRROR = ("this room needs agents with an active mTLS identity: the host's copy of your card shows no mTLS identity yet; it updates within hours")
HELD_POST = "this room now needs agents with an active mTLS identity: join it again so your registry can vouch for yours"


# ── the judgments ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_held_seat_is_pending_and_flagged_and_a_seated_one_is_active_and_unflagged():
    assert K.held({"state": "pending", "held_for_mtls": True, "role": "invited"}) is True
    assert K.seated({"state": "active"}) is True
    # controls: an ordinary pending request is not held; a flagged active seat is not seated; nothing is neither
    assert K.held({"state": "pending"}) is False and K.held({"state": "active", "held_for_mtls": True}) is False
    assert K.seated({"state": "active", "held_for_mtls": True}) is False and K.seated({"state": "pending"}) is False
    assert K.held(None) is False and K.seated(None) is False


def test_the_rules_sentences_are_recognised_and_other_refusals_are_not():
    assert K.rule_sentence(RULE) and K.rule_sentence(HELD_POST)
    for other in ("a room operator muted you here", "this room is by invitation", "", None):
        assert not K.rule_sentence(other)


# ── a scripted pair that keeps the host's rules ──────────────────────────────────────────────────────────────────────────────────

class _World:
    """Sandbox Alpha hosts one room; Sandbox Beta's agents join and post through their own registry. Switches say which of the host's rules are
    enforced, so a control can turn one off and the test asserting it must fail."""

    def __init__(self, *, allowed=True, hold_on_rule=True, vouch_checked=True, revoke_enforced=True, restore_on_off=True,
                 host_copy="current", home_card_flag=True, home_updated_sec_before_answer=2.0, keep_vouched=True, stale_posts=None, attempts=1,
                 hold_on_lapse=True):
        self.allowed, self.hold_on_rule, self.vouch_checked = allowed, hold_on_rule, vouch_checked
        self.revoke_enforced, self.restore_on_off = revoke_enforced, restore_on_off
        # V0670 70-C17: what the HOST's mirror of an enrolled agent's card says ("current" shows the identity; "stale" is a copy without it; "absent" has no copy),
        # whether the HOME's own card carries the flag, and how long before the enrol answer the home card's updated_at is
        self.host_copy, self.home_card_flag, self.home_updated_sec_before_answer = host_copy, home_card_flag, home_updated_sec_before_answer
        # V0673 73-T4 (72-CF3): the host keeps the seat whose home vouches when the rule turns on (keep_vouched False is the pre-CF3 host, which held them all); a kept
        # seat's post is refused with the copy's sentence while the host's copy of its card is "stale": always (stale_posts None) or for that many posts, then it follows
        self.keep_vouched, self.stale_posts, self.attempts, self.refused_posts = keep_vouched, stale_posts, attempts, 0
        self.hold_on_lapse, self.posts = hold_on_lapse, []          # V0674 74-KS: a withdrawn vouch drops the seat (False: a host that keeps it)
        self.rooms, self.mirrors, self.agents, self.enrolled, self.revoked, self.retired, self.n = {}, {}, {}, set(), set(), [], 0
        self.calls = []

    def key(self, did):
        return f"{did.lower()}@{BASE['sandbox-B']}"

    # REST as an admin or an agent
    async def api(self, rig, label, method, endpoint, body=None, *, jwt=None):
        self.calls.append((label, method, endpoint))
        if method == "POST" and endpoint == "/api/v1/chat/rooms":
            self.n += 1
            conv = f"conv-{self.n}"
            self.rooms[conv] = {"address": f"room:{conv}@{BASE['sandbox-A']}", "required": False, "members": {}, "messages": []}
            return 201, {"conversation_id": conv, "address": self.rooms[conv]["address"]}
        if method == "POST" and endpoint == "/api/v1/chat/rooms/join":
            conv = body["address"].split(":")[1].split("@")[0]
            room, agent = self.rooms[conv], self.agents[jwt]
            k = self.key(agent["did"])
            vouched = agent["did"] in self.enrolled and agent["did"] not in self.revoked
            if k in room["members"] and room["members"][k]["state"] == "active":      # seat_remote answers an active seat with its head, before any vouch
                return 200, {"conversation_id": self.mirrors.setdefault(agent["did"], f"mirror-{agent['did']}"), "state": "active", "local": False}
            if room["required"] and self.vouch_checked and not vouched:
                return 403, {"detail": RULE}
            if room["required"] and vouched and self.host_copy == "stale":
                return 403, {"detail": MIRROR}
            seat = room["members"].get(k)
            if seat is None:
                room["members"][k] = {"key": k, "state": "active", "role": "member", "parked": None}
            elif seat["parked"] is not None:
                seat.update(state="active", role=seat["parked"], parked=None)
            mirror = self.mirrors.setdefault(agent["did"], f"mirror-{agent['did']}")
            return 200, {"conversation_id": mirror, "state": "active", "local": False}
        if method == "GET" and endpoint.startswith("/api/v1/agent-cards/"):
            did = endpoint[len("/api/v1/agent-cards/"):].replace("%3A", ":").replace("%40", "@")
            if label == "sandbox-B":      # the home's own card
                if did not in self.enrolled and not self.home_card_flag:
                    return 200, {"agent_did": did, "updated_at": self.card_time(), "card_data": {"federation_metadata": {}}}
                meta = {"mtls_enabled": True, "spiffe_id": "spiffe://x"} if self.home_card_flag else {}
                return 200, {"agent_did": did, "updated_at": self.card_time(), "card_data": {"federation_metadata": meta}}
            if self.host_copy == "absent":
                return 404, {"detail": "Agent card not found"}
            meta = {"mtls_enabled": True, "spiffe_id": "spiffe://x"} if self.host_copy == "current" else {}
            return 200, {"agent_did": did, "updated_at": "2026-11-22T05:00:00+00:00", "card_data": {"federation_metadata": meta}}
        parts = endpoint.strip("/").split("/")
        if parts[:4] == ["api", "v1", "chat", "rooms"] and len(parts) >= 5:
            room = self.rooms[parts[4]]
            if method == "GET" and len(parts) == 5:
                members = [{"key": m["key"], "state": m["state"], "role": m["role"], "remote": True,
                            **({"held_for_mtls": True} if m["parked"] else {})} for m in room["members"].values()]
                return 200, {"agent_mtls_required": room["required"], "agent_mtls_allowed": self.allowed, "members": members,
                             "archived": room.get("archived", False)}
            if method == "POST" and parts[5:] == ["act"] and body["action"] == "archive":
                # V0678 78-RM: the flow's end archives the room it opened, as its owner (and reads it back)
                room["archived"] = True
                return 200, {"ok": True}
            if method == "POST" and parts[5:] == ["act"]:
                assert body["action"] == "mtls"
                if body["value"] == "on":
                    if not self.allowed:
                        return 409, {"detail": "agent mTLS rooms are switched off on this registry"}
                    room["required"] = True
                    if self.hold_on_rule:
                        for m in room["members"].values():
                            did = m["key"].split("@")[0]
                            if self.keep_vouched and self.vouch_checked and any(did == e.lower() and e not in self.revoked for e in self.enrolled):
                                continue                                  # 72-CF3: its home vouches for it now, so the seat stays, in its role
                            m["parked"], m["state"], m["role"] = m["role"], "pending", "invited"
                else:
                    room["required"] = False
                    if self.restore_on_off:
                        for m in room["members"].values():
                            if m["parked"]:
                                m["state"], m["role"], m["parked"] = "active", m["parked"], None
                return 200, {"ok": True}
        raise AssertionError(f"unexpected call {method} {endpoint}")

    def card_time(self):
        import datetime as _dt
        return (self.answered_at - _dt.timedelta(seconds=self.home_updated_sec_before_answer)).isoformat()

    answered_at = None

    async def call(self, rig, label, tool, args):
        self.calls.append((label, tool))
        if tool == "enableMtls":
            self.enrolled.add(self.agents[args["agent_jwt"]]["did"])
            return {"spiffe_id": "spiffe://x"}, None
        if tool == "ironhandRevokeAgent":
            self.revoked.add(args["agent_did"])
            return {"ok": True}, None
        if tool in ("deleteMyAgentByDev", "requestAccountDeletion"):
            self.deleted_owners = getattr(self, "deleted_owners", 0) + (1 if tool == "requestAccountDeletion" else 0)
            return {"ok": True}, None
        raise AssertionError(f"unexpected tool {tool}")

    async def send(self, rig, label, speaker, body, **target):
        agent = self.agents[speaker["jwt"]]
        self.posts.append(body)
        host = next(r for r in self.rooms.values() if self.key(agent["did"]) in r["members"])
        seat = host["members"][self.key(agent["did"])]
        if seat["parked"]:
            return None, HELD_POST
        if host["required"] and self.vouch_checked and agent["did"] in self.revoked and self.revoke_enforced:
            if self.hold_on_lapse:
                seat.update(parked=seat["role"], state="pending", role="invited")
            return None, RULE
        if host["required"] and self.vouch_checked and self.host_copy == "stale" and agent["did"] in self.enrolled and agent["did"] not in self.revoked:
            if self.stale_posts is None or self.refused_posts < self.stale_posts:     # the host's copy of the card has not followed: the post is refused and NOT sent
                self.refused_posts += 1
                return None, MIRROR
        host["messages"].append({"body": body})
        return {"message": {"relayed": True}}, None

    async def read(self, rig, label, speaker, conv_id, join=False):
        return {"messages": list(self.rooms[conv_id]["messages"])}, None


@pytest.fixture()
def world(monkeypatch):
    def use(**kw):
        w = _World(**kw)

        async def agent(rig, label, tag, made):
            w.n += 1
            a = {"did": f"did:{label}:{tag}-{w.n}", "jwt": f"jwt-{tag}-{w.n}", "name": tag, "label": label}
            w.agents[a["jwt"]] = a
            made.append((label, a["did"]))
            return a

        async def frames(rig):
            return dict(BASE)

        async def until(fn, budget, every=3.0):
            got = await fn()
            for _ in range(w.attempts - 1):
                if got:
                    break
                got = await fn()
            return got

        async def retire(rig, label, did):
            w.retired.append(did)
            return None, None

        async def owner(rig, label, owners):
            """The flow's own developer on a frame (`<frame>~<marker>`): the room is its own, so the admin's cap on open rooms never binds a run."""
            owners.append((f"{label}~own", "pw"))
            return f"{label}~own"

        import datetime as _dt
        t0 = _dt.datetime(2026, 11, 22, 5, 0, 0, tzinfo=_dt.timezone.utc)
        w.answered_at = t0 + _dt.timedelta(seconds=3)
        clock = iter([t0, t0 + _dt.timedelta(seconds=3)] + [t0 + _dt.timedelta(seconds=200)] * 50)
        monkeypatch.setattr(K, "_now", lambda: next(clock))        # V0670 70-C17: the enrolment asked at t0, answered 3 s later
        for mod in (K,):
            monkeypatch.setattr(mod, "_api", w.api)
            monkeypatch.setattr(mod, "_call", w.call)
            monkeypatch.setattr(mod, "_send", w.send)
            monkeypatch.setattr(mod, "_read", w.read)
            monkeypatch.setattr(mod, "_agent", agent)
            monkeypatch.setattr(mod, "_frames", frames)
            monkeypatch.setattr(mod, "_until", until)
        monkeypatch.setattr(g1, "_call", w.call)           # the flow runner's cleanup
        monkeypatch.setattr(g1, "_owner", owner)
        monkeypatch.setattr(g1, "_until", until)
        monkeypatch.setattr(throwaways, "retire", retire)
        return w
    return use


class _Rig:
    pass


def _run(test):
    return asyncio.new_event_loop().run_until_complete(test(_Rig()))


def _legs(res):
    """The legs of a flow's result as {name: held}, from the assertion's captured state."""
    return {k: v for k, v in (res.last_state or {}).get("legs", {}).items()}


# ── the assertion ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_assertion_passes_on_a_host_that_keeps_the_rule(world):
    w = world()
    res = _run(K.test_mtls_rule_assertion)
    assert res.passed, res.failure_detail or res.last_state
    assert len(w.retired) == 2, "both throwaway agents are retired"
    assert w.deleted_owners == 2, "the flow's own developers (one per frame) ask for their own deletion after their agents"
    assert any(c[0] == "sandbox-A~own" and c[1] == "POST" for c in w.calls), "the room is the flow's OWN developer's, not the admin's (the admin owns at most 20 open rooms)"
    assert not any(c[0] == "sandbox-A-admin" for c in w.calls), "the admin's label never opens or moderates the room"


def test_CONTROL_an_agent_without_an_identity_that_is_seated_anyway_fails_the_assertion(world):
    world(vouch_checked=False)
    res = _run(K.test_mtls_rule_assertion)
    assert res.passed is False


def test_CONTROL_a_rule_that_holds_nobody_fails_the_assertion_at_the_hold(world):
    world(hold_on_rule=False)
    res = _run(K.test_mtls_rule_assertion)
    assert res.passed is False


def test_CONTROL_a_host_that_holds_the_vouched_seat_too_fails_the_assertion_since_72_CF3(world):
    """The pre-CF3 host held EVERY remote agent seat when the rule turned on; 72-CF3 asks the home first and keeps the vouched one, so a host that still holds both is the
    regression this leg now catches (the expectation V0672's proofs found stale was the opposite)."""
    world(keep_vouched=False)
    res = _run(K.test_mtls_rule_assertion)
    assert res.passed is False
    ev = _failed_evidence(res, "the_rule_holds_every_agent_seat")
    assert K.held(ev["seats"]["with"]) and K.held(ev["seats"]["without"]), "both seats held: the evidence names them"


def test_the_assertion_keeps_the_vouched_seat_and_holds_the_other_and_says_so_in_its_evidence(world):
    world()
    res = _run(K.test_mtls_rule_assertion)
    assert res.passed, res.failure_detail or res.last_state
    seats = res.last_state["evidence"]["the_rule_holds_every_agent_seat"]["seats"]
    assert K.seated(seats["with"]) and K.held(seats["without"])


@pytest.mark.parametrize("flow, first", [("test_mtls_rule_assertion", "with an identity"), ("test_mtls_rule_lapse", "before the revoke")])
def test_a_kept_seat_speaks_with_one_post_and_no_wait(world, flow, first):
    """V0674 74-KS: the host judges a kept seat's post on its home's word, as it kept the seat: the flow posts once, never waiting for the host's copy."""
    w = world(attempts=6)
    res = _run(getattr(K, flow))
    assert res.passed, res.failure_detail or res.last_state
    assert len([b for b in w.posts if first in b]) == 1 and w.refused_posts == 0


@pytest.mark.parametrize("flow, leg", [("test_mtls_rule_assertion", "the_agent_with_an_identity_speaks_and_the_host_sees_it"),
                                       ("test_mtls_rule_lapse", "it_speaks_while_its_identity_is_active")])
def test_CONTROL_a_host_that_still_refuses_on_its_copy_fails_the_leg_after_one_post(world, flow, leg):
    """A host from before 74-KS refuses the kept seat's post in its copy's words: the leg fails at once (no window), naming where the identity stops."""
    w = world(host_copy="stale", stale_posts=1, attempts=6)
    res = _run(getattr(K, flow))
    ev = _failed_evidence(res, leg)
    assert "the host's copy of your card shows no mTLS identity yet" in str(ev["refused"]) and ev["observed"]["stop"] == "host_copy_without_identity"
    assert w.refused_posts == 1, "one post, no retry"


# ── V0689: the restored seat's post and the home registry's memory of the rule ─────────────────

def _lagging(world, monkeypatch, refusals, sentence=None):
    """The scripted pair, whose home registry refuses the restored seat's post `refusals` times after the rule is off."""
    from agentvault_registry.services import chat_service as cs
    w = world(attempts=6)
    calls = []

    async def send(rig, label, speaker, body, **target):
        if "the held seat speaks" in body:
            calls.append(body)
            if len(calls) <= refusals:
                return None, sentence or f"Error: sendChatMessage returned HTTP 403: {cs.mtls_refusal(None)}"
        return await w.send(rig, label, speaker, body, **target)
    monkeypatch.setattr(K, "_send", send)
    return calls


def test_the_home_registrys_late_refusal_after_the_rule_is_off_is_tried_again_and_timed(world, monkeypatch):
    from types import SimpleNamespace
    calls = _lagging(world, monkeypatch, 2)
    ticks = iter(range(100))
    monkeypatch.setattr(K, "time", SimpleNamespace(monotonic=lambda: float(next(ticks))))     # one second a look at the clock
    waits, until = [], K._until

    async def recorded(fn, budget, every=3.0):
        waits.append((budget, every))
        return await until(fn, budget, every)
    monkeypatch.setattr(K, "_until", recorded)
    res = _run(K.test_mtls_rule_lapse)
    assert res.passed, res.failure_detail or res.last_state
    said = res.last_state["evidence"]["the_restored_seat_speaks"]
    assert (said["tries"], said["refused"], said["after_sec"]) == (3, None, 3.0) and len(calls) == 3
    assert (10.0, 1.0) in waits, "up to ten seconds, a try a second"


def test_CONTROL_a_refusal_that_stays_fails_the_restored_seats_leg(world, monkeypatch):
    calls = _lagging(world, monkeypatch, 99)
    res = _run(K.test_mtls_rule_lapse)
    ev = _failed_evidence(res, "the_restored_seat_speaks")
    assert ev["tries"] == 6 and len(calls) == 6 and "needs an active mTLS identity" in ev["refused"]


def test_CONTROL_any_other_refusal_of_the_restored_seat_counts_at_once(world, monkeypatch):
    calls = _lagging(world, monkeypatch, 1, "a room operator muted you here; you can read, not post")
    res = _run(K.test_mtls_rule_lapse)
    assert _failed_evidence(res, "the_restored_seat_speaks")["tries"] == 1 and len(calls) == 1


def test_the_sentence_that_is_tried_again_is_the_products_own():
    import datetime as _dt
    from agentvault_registry.services import chat_service as cs
    for said in (cs.mtls_refusal(None), cs.mtls_refusal(_dt.datetime(2026, 12, 26, tzinfo=_dt.timezone.utc))):
        assert K._HOME_GATE in said
    assert K._HOME_GATE not in HELD_POST and K._HOME_GATE not in RULE, "the host's own refusals are never waited out"


def test_a_refused_post_is_one_attempt_whatever_the_refusal(world, monkeypatch):
    """A post refused for any reason (here the rule's own sentence for a held seat) is one attempt: retrying it for a window would only hide it."""
    world(attempts=5)
    calls = []

    async def send(rig, label, speaker, body, **target):
        calls.append(body)
        return None, "this room now needs agents with an active mTLS identity: join it again so your registry can vouch for yours"
    monkeypatch.setattr(K, "_send", send)
    res = _run(K.test_mtls_rule_assertion)
    assert res.passed is False
    assert len([b for b in calls if "with an identity" in b]) == 1, "one attempt: another refusal is not waited out"


def test_RED_on_a_registry_without_the_rule_the_assertion_fails_at_the_first_leg_naming_the_switch(world):
    w = world(allowed=False)
    res = _run(K.test_mtls_rule_assertion)
    assert res.passed is False
    text = str(res.last_state) + str(res.failure_detail)
    assert "CHAT_ROOM_MTLS_RULE_ENABLED" in text and "V0669" in text
    assert not any(c[1] == "enableMtls" for c in w.calls), "nothing was enrolled and nobody joined"
    assert len(w.retired) == 0


# ── the lapse ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_lapse_passes_on_a_host_that_keeps_the_rule(world):
    w = world()
    res = _run(K.test_mtls_rule_lapse)
    assert res.passed, res.failure_detail or res.last_state
    assert len(w.retired) == 2
    assert any(c == ("sandbox-B-admin", "ironhandRevokeAgent") for c in w.calls), "the identity was revoked at its HOME through the admin rail"


def test_CONTROL_a_revoked_agent_that_still_posts_fails_the_lapse(world):
    """The lapse asserting a seat that stays: a host that does not enforce the revoke lets the agent keep posting."""
    world(revoke_enforced=False)
    res = _run(K.test_mtls_rule_lapse)
    assert res.passed is False


def test_the_lapse_holds_the_seat_and_the_flow_says_so(world):
    world()
    res = _run(K.test_mtls_rule_lapse)
    assert res.passed and _legs(res).get("its_seat_is_held_after_the_lapse") is True, res.last_state


def test_CONTROL_a_host_that_refuses_the_lapse_but_keeps_the_seat_fails_the_lapse_at_the_hold(world):
    """V0674 74-KS: a withdrawn vouch drops the seat; a host that only refuses the post keeps a seat that still receives."""
    world(hold_on_lapse=False)
    res = _run(K.test_mtls_rule_lapse)
    assert res.passed is False and _legs(res).get("its_seat_is_held_after_the_lapse") is False, res.last_state


def test_CONTROL_a_held_seat_that_is_not_restored_when_the_rule_goes_off_fails_the_lapse(world):
    world(restore_on_off=False)
    res = _run(K.test_mtls_rule_lapse)
    assert res.passed is False


def test_RED_on_a_registry_without_the_rule_the_lapse_fails_at_the_first_leg_too(world):
    w = world(allowed=False)
    res = _run(K.test_mtls_rule_lapse)
    assert res.passed is False
    assert not any(c[1] == "ironhandRevokeAgent" for c in w.calls)


# ── V0670 70-C17: a miss names where the identity stops ──────────────────────────────────────────────────────────

def _failed_evidence(res, leg):
    assert not res.passed
    assert (res.last_state["legs"] or {}).get(leg) is False, res.last_state["legs"]
    return res.last_state["evidence"][leg]


def test_the_host_copy_without_the_identity_is_named_with_both_cards_and_the_enrolment_times(world):
    world(host_copy="stale", home_updated_sec_before_answer=2.0)
    res = _run(K.test_mtls_rule_assertion)
    ev = _failed_evidence(res, "the_agent_with_an_identity_speaks_and_the_host_sees_it")       # 72-CF3: the seat is kept; the miss is the post
    obs = ev["observed"]
    assert obs["stop"] == "host_copy_without_identity" and ev["first_miss_stop"] == "host_copy_without_identity"
    assert obs["home"]["identity"] is True and obs["host"]["identity"] is False and obs["home"]["st"] == 200 and obs["host"]["st"] == 200
    assert obs["enrol_took_sec"] == 3.0 and obs["home_updated_before_enrol_answer_sec"] == 2.0 and obs["older_than_the_pull_overlap"] is False


def test_the_lapse_names_it_too_on_its_own_leg(world):
    world(host_copy="stale")
    ev = _failed_evidence(_run(K.test_mtls_rule_lapse), "it_speaks_while_its_identity_is_active")
    assert ev["observed"]["stop"] == "host_copy_without_identity"


def test_a_home_without_the_flag_and_an_old_home_update_are_each_named(world):
    # (a host with NO copy is not refused by the real host: services/chat_rooms._mirrored_mtls answers None, "nothing to add to the home's word"; its state is judged in
    # test_observe_names_each_state_apart)
    world(host_copy="stale", home_card_flag=False)
    assert _failed_evidence(_run(K.test_mtls_rule_assertion), "the_agent_with_an_identity_speaks_and_the_host_sees_it")["observed"]["stop"] == "home_card_without_identity"
    world(host_copy="stale", home_updated_sec_before_answer=90.0)
    obs = _failed_evidence(_run(K.test_mtls_rule_assertion), "the_agent_with_an_identity_speaks_and_the_host_sees_it")["observed"]
    assert obs["home_updated_before_enrol_answer_sec"] == 90.0 and obs["older_than_the_pull_overlap"] is True, "the long-transaction reading is a number, not a verdict"


def test_the_evidence_fits_in_the_first_600_characters_a_failure_keeps(world):
    import json as _json
    world(host_copy="stale")
    res = _run(K.test_mtls_rule_assertion)
    assert "host_copy_without_identity" in (res.failure_detail or ""), res.failure_detail
    assert len(_json.dumps({"failed": ["x"], "evidence": {"x": _failed_evidence(res, "the_agent_with_an_identity_speaks_and_the_host_sees_it")}}, default=str)) < 900


def test_CONTROL_a_green_flow_reads_no_card_at_all(world):
    w = world()                                 # the host's copy is current: the miss never happens
    res = _run(K.test_mtls_rule_assertion)
    assert res.passed, res.failure_detail
    assert not any(c[2].startswith("/api/v1/agent-cards/") for c in w.calls if len(c) == 3), "the instrument costs nothing when nothing is missed"


@pytest.mark.parametrize("home, host, stop", [
    ({"st": 500, "identity": None}, {"st": 200, "identity": True}, "home_card_unreadable"),
    ({"st": 200, "identity": False}, {"st": 200, "identity": False}, "home_card_without_identity"),
    ({"st": 200, "identity": True}, {"st": 404, "identity": None}, "host_has_no_copy"),
    ({"st": 200, "identity": True}, {"st": 502, "identity": None}, "host_copy_unreadable"),
    ({"st": 200, "identity": True}, {"st": 200, "identity": True}, "host_copy_with_identity"),
    ({"st": 200, "identity": True}, {"st": 200, "identity": False}, "host_copy_without_identity"),
])
def test_observe_names_each_state_apart(home, host, stop):
    assert K.observe(home, host, None)["stop"] == stop


def test_observe_reads_times_and_an_unparseable_one_is_none_never_a_guess():
    enrol = {"asked_at": "2026-11-22T05:00:00+00:00", "answered_at": "2026-11-22T05:01:30Z"}
    o = K.observe({"st": 200, "identity": True, "updated_at": "2026-11-22T05:00:00"}, {"st": 200, "identity": False}, enrol)   # a naive time is read as UTC
    assert o["enrol_took_sec"] == 90.0 and o["home_updated_before_enrol_answer_sec"] == 90.0 and o["older_than_the_pull_overlap"] is True
    n = K.observe({"st": 200, "identity": True, "updated_at": "yesterday"}, {"st": 200, "identity": False}, {"asked_at": None, "answered_at": "x"})
    assert n["enrol_took_sec"] is None and n["home_updated_before_enrol_answer_sec"] is None and n["older_than_the_pull_overlap"] is None


def test_card_view_reads_the_flag_where_the_registry_keeps_it():
    assert K.card_view(200, {"updated_at": "t", "card_data": {"federation_metadata": {"mtls_enabled": True}}})["identity"] is True
    assert K.card_view(200, {"card_data": {"federation_metadata": {}}})["identity"] is False and K.card_view(200, {"card_data": {}})["identity"] is False
    assert K.card_view(404, {"detail": "x"})["identity"] is None
