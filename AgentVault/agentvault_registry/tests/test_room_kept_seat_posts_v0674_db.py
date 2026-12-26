"""V0674 74-KS (order gwo_0edac967f9d34aa564d5b318; V0674 row 27, 73-T4's question, work room seq 1083, ruled by session-lead seq 1084): a kept agent
seat in an mTLS room posts on its kept state, not the host's lagging copy of its card. On a REAL Postgres through the REAL routes, two registries side by side
(70-C7's harness, as 72-CF3's test uses it).

Measured on V0673: since 72-CF3 the host keeps a remote agent's seat on its HOME's word when the rule turns on, but a post from that seat was still judged on
the HOST's copy of the agent's card (services/chat_rooms.vouched_or_raise: "the host's copy of your card shows no mTLS identity yet; it updates within hours"),
and so was a join under the rule: a kept seat could not post for hours. Two paths to one truth disagreed.

Pinned: one predicate for the seat, the join and the post (services/chat_rooms.vouch_verdict): the home's word, the one the act carried and the one the host
asks, remembered at most fed.WORD_TTL_S and re-asked when older; never the copy.
  1. a kept seat posts at once while the host's copy of its card shows no identity (red before: refused in the copy's words);
  2. an agent its home vouches for joins a room under the rule while the host's copy shows none (red before: refused);
  3. a withdrawn vouch refuses the post AND drops the seat (held for its home's word, its role kept), so the next post reads the held sentence (red before: the
     seat stayed active, still receiving);
  4. a remembered vouch older than the bound is re-asked: the home's lapse since is seen, and the seat is dropped (red before: also refused on the copy);
  5. control: a remembered vouch younger than the bound is used without a question, and a lapse the post itself carries still refuses.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import time
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_room_join_states_v0670_db import (  # noqa: E402,F401  (`two` is the harness's fixture)
    HOME, HOST, LEAD, _call, two,
)
from tests.test_room_mtls_on_keeps_vouched_agents_v0672_db import (  # noqa: E402
    AS_GOOD, GOOD, GOOD_KEY, _on, _seat, _seated,
)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402

LAPSED = "this room needs agents with an active mTLS identity: your registry says yours is not active"
HELD = "this room now needs agents with an active mTLS identity: join it again so your registry can vouch for yours"


@pytest.fixture(autouse=True)
def _rule_on_here(monkeypatch):
    monkeypatch.setenv("CHAT_ROOM_MTLS_ENABLED", "true")
    fed._WORD_ASKED.clear()


async def _lagging_copy(w, did=GOOD):
    """The host's copy of the agent's card, from before its home enrolled it: no mTLS identity (the copy follows within hours)."""
    async with w.host() as db:
        db.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=1, name=f"copy-{did[-3:]}", description="d",
                                card_data={"name": did[-3:], "federation_metadata": {"mtls_enabled": False}}, is_active=True))
        await db.commit()


async def _home_conv(w):
    async with w.home() as db:
        return (await db.execute(select(models.Conversation.id).where(models.Conversation.host_registry == HOST))).scalar()


async def _post(w, body):
    return await _call(w, "home", AS_GOOD, "POST", f"/api/v1/chat/conversations/{await _home_conv(w)}/messages",
                       json={"kind": "text", "body": body, "client_ref": f"ref-{uuid.uuid4().hex}"})


async def _relay(w, body, word):
    """What GOOD's home sends the host for one of its posts (the relay route, as the home's federation client calls it)."""
    return await _call(w, "host", LEAD, "POST", "/api/v1/federation/chat/relay-send",
                       json={"conversation_ref": w.room, "sender_key": GOOD_KEY, "sender_display": "agent-aaa", "kind": "text", "body": body,
                             "client_ref": f"ref-{uuid.uuid4().hex}", "sender_mtls": word})


async def _host_has(w, body):
    async with w.host() as db:
        return bool((await db.execute(text("SELECT count(*) FROM chat_messages WHERE conversation_id = :c AND body = :b"),
                                      {"c": w.room, "b": body})).scalar())


async def _lapse_at_home(w, did=GOOD):
    async with w.home() as db:
        await db.execute(text("UPDATE agents SET mtls_revoked_at = now() WHERE did = :d"), {"d": did})
        await db.commit()


def _asked(monkeypatch):
    """Count the host's questions to a home for its agents' word (the real question, through the harness's transport)."""
    asked = []
    real = fed.peer_client

    def counting(target, kwargs):
        c = real(target, kwargs)
        post = c.post

        async def p(url, *a, **k):
            if url.endswith("/api/v1/federation/chat/agents/mtls"):
                asked.append((k.get("json") or {}).get("dids"))
            return await post(url, *a, **k)
        c.post = p
        return c
    monkeypatch.setattr(fed, "peer_client", counting)
    return asked


async def test_a_kept_seat_posts_at_once_while_the_hosts_copy_of_its_card_lags(two):
    await _seated(two)
    await _lagging_copy(two)
    await _on(two)
    assert (await _seat(two, GOOD_KEY)).state == "active"                              # kept on its home's word (72-CF3)
    r = await _post(two, "kept and speaking")
    assert r.status_code == 201, r.text                                                 # red before: the copy's sentence, the post NOT sent
    assert await _host_has(two, "kept and speaking")


async def test_an_agent_its_home_vouches_for_joins_under_the_rule_while_the_hosts_copy_lags(two):
    await _on(two)                                                                      # the rule first: the join is judged under it
    async with two.home() as db:
        db.add(models.Agent(did=GOOD, client_id="c-good", hashed_client_secret="x", creator_developer_id=6, status="active", mtls_enabled=True))
        await db.commit()
    await _lagging_copy(two)
    act = f"/api/v1/chat/rooms/{two.room}/act"
    assert (await _call(two, "host", LEAD, "POST", act, json={"action": "invite", "member": GOOD_KEY})).status_code == 200
    r = await _call(two, "home", AS_GOOD, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{two.room}@{HOST}"})
    assert r.status_code == 200, r.text                                                 # red before: refused on the copy
    assert (await _seat(two, GOOD_KEY)).state == "active"


async def test_a_withdrawn_vouch_refuses_the_post_and_drops_the_seat(two):
    await _seated(two)
    await _on(two)
    await _lapse_at_home(two)
    r = await _post(two, "after the lapse")
    assert r.status_code == 403 and LAPSED in r.text, r.text
    seat = await _seat(two, GOOD_KEY)
    assert (seat.state, seat.role, seat.parked_role) == ("pending", "invited", "member")  # red before: active, still receiving
    assert not await _host_has(two, "after the lapse")
    r = await _relay(two, "the next request", {"enrolled": True, "revoked_at": None})
    assert r.status_code == 403 and HELD in r.text, r.text                               # held until its home vouches again (its next join)


async def test_a_remembered_vouch_older_than_the_bound_is_re_asked(two, monkeypatch):
    await _seated(two)
    await _on(two)
    await _lapse_at_home(two)
    fed._WORD_ASKED[(HOME, GOOD.lower())] = (time.monotonic() - fed.WORD_TTL_S - 1, (True, None))    # remembered active, past the bound
    asked = _asked(monkeypatch)
    r = await _relay(two, "on a stale claim", {"enrolled": True, "revoked_at": None})     # the post's own word claims active
    assert r.status_code == 403 and LAPSED in r.text, r.text
    assert asked == [[GOOD]]                                                             # the home was asked again
    assert (await _seat(two, GOOD_KEY)).state == "pending"


async def test_CONTROL_a_vouch_younger_than_the_bound_is_used_and_a_carried_lapse_still_refuses(two, monkeypatch):
    await _seated(two)
    await _lagging_copy(two)
    await _on(two)
    fed._WORD_ASKED[(HOME, GOOD.lower())] = (time.monotonic(), (True, None))            # remembered active a moment ago
    asked = _asked(monkeypatch)
    r = await _relay(two, "within the bound", {"enrolled": True, "revoked_at": None})
    assert r.status_code == 201, r.text
    assert asked == []                                                                   # no question: the bound keeps the busiest agent cheap
    r = await _relay(two, "a carried lapse", {"enrolled": True, "revoked_at": "2026-11-23T18:00:00+00:00"})
    assert r.status_code == 403 and LAPSED in r.text, r.text                             # a lapse in either word is no vouch
    assert (await _seat(two, GOOD_KEY)).state == "pending"


# V0674 release follow-through (session-lead, work room seq 1398; the pair proof's room mTLS lapse test on 19947e465a6a): the post above reaches
# the host only because the harness's copy never learns the rule. A copy that knows it (as a delivery or a join leaves it) refuses its own
# agent first, and the host never sees the post: the seat stayed active, still receiving. Now the home tells the host its word
# (POST /federation/chat/state, as a join carries it), and the host holds the seat on a carried lapse.
async def _copy_knows_the_rule(w):
    """The home's copy of the room as a delivery or a join leaves it once the host turned the rule on."""
    async with w.home() as db:
        await db.execute(text("UPDATE conversations SET agent_mtls_required = true WHERE id = :c"), {"c": await _home_conv(w)})
        await db.commit()


async def _state(w, word):
    """What GOOD's home sends the host to state its seat with its word (the state route, as a join carries the word)."""
    return await _call(w, "host", LEAD, "POST", "/api/v1/federation/chat/state",
                       json={"conversation_ref": w.room, "participant_key": GOOD_KEY, "state": "active", "member_mtls": word})


async def test_a_lapse_the_copy_refuses_first_still_holds_the_seat_at_the_host(two):
    await _seated(two)
    await _on(two)
    await _copy_knows_the_rule(two)
    await _lapse_at_home(two)
    r = await _post(two, "refused at home")
    assert r.status_code == 403 and "yours was revoked at" in r.text, r.text            # the home's own sentence: the copy refused first
    assert not await _host_has(two, "refused at home")                                # the post itself never left the home
    seat = await _seat(two, GOOD_KEY)
    assert (seat.state, seat.role, seat.parked_role) == ("pending", "invited", "member")  # red before: active, still receiving


async def test_the_host_holds_a_seated_agent_whose_home_states_a_lapse(two):
    await _seated(two)
    await _on(two)
    r = await _state(two, {"enrolled": False, "revoked_at": "2026-11-24T09:00:00+00:00"})
    assert r.status_code == 200, r.text
    seat = await _seat(two, GOOD_KEY)
    assert (seat.state, seat.role, seat.parked_role) == ("pending", "invited", "member")  # red before: active (a seated member returned early)


async def test_CONTROL_an_active_word_or_a_room_without_the_rule_leaves_the_seat_and_asks_nothing(two, monkeypatch):
    asked = _asked(monkeypatch)
    await _seated(two)
    r = await _state(two, {"enrolled": False, "revoked_at": "2026-11-24T09:00:00+00:00"})       # the room asks nothing yet
    assert r.status_code == 200, r.text
    assert (await _seat(two, GOOD_KEY)).state == "active"
    await _on(two)
    asked.clear()
    r = await _state(two, {"enrolled": True, "revoked_at": None})                          # a seated member's home states an active word again
    assert r.status_code == 200, r.text
    seat = await _seat(two, GOOD_KEY)
    assert (seat.state, seat.role) == ("active", "member") and asked == []               # unchanged, and no question to its home


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
