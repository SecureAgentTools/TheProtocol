"""V0690 90-RM (order gwo_316d21ba3790e7a5519907c0): rooms other people can use, on a REAL Postgres through the REAL routes,
two registries side by side (the harness of tests/test_room_join_states_v0670_db.py).

What this pins:
  1. an invitation is a first contact and obeys the invited person's own rules (a block, the daily limit for strangers, the
     contact rule), and it looks up the person first;
  2. a link works once and ends after seven days; a look never uses it; its maker must still be allowed to invite at the
     press; its secret is stored nowhere and logged nowhere; a link of one registry opens from another;
  3. who may invite is the owner's choice;
  4. a room is listed only when its owner says so, and never a room by invitation;
  5. a room passes to a new owner only when they say yes, and the rooms are counted by the owner's seat.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import uuid

import httpx
import pytest

# before the harness is imported: its own skip would be counted as that file's, not this one's
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)
from sqlalchemy import select, text

from agentvault_registry import models
from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs
from tests.test_room_join_states_v0670_db import (  # noqa: F401 - `two` is the harness fixture
    ADA, ADA_KEY, HOME, HOST, JOAN, LEAD, LEAD_AGENT, MAX, MOD, _agent, _call, _dev, _drain, _lanes, _lines, _seat, two)

DEAD = "This link does not work any more."
EVE, KIM = _dev(4, "eve"), _dev(6, "kim")          # two people of the host who are in no room


@pytest.fixture
async def w(two, monkeypatch):
    """The harness plus two strangers, a fresh counter for every limit, and nothing shared between tests."""
    counts: dict = {}

    async def _gate(key, limit, window_s):
        counts[key] = counts.get(key, 0) + 1
        return counts[key] <= limit
    monkeypatch.setattr(cs, "_rate_gate", _gate)
    two.counts = counts
    async with two.host() as db:
        for i, name in ((4, "eve"), (6, "kim")):
            db.add(models.Developer(id=i, name=name, email=f"{name}@example.org", hashed_password="x", handle=name,
                                    is_verified=True))
        await db.commit()
    return two


async def _act(w, who, action, member=None, value=None, room=None):
    body = {k: v for k, v in (("action", action), ("member", member), ("value", value)) if v is not None}
    return await _call(w, "host", who, "POST", f"/api/v1/chat/rooms/{room or w.room}/act", json=body)


async def _info(w, who, room=None, registry="host"):
    r = await _call(w, registry, who, "GET", f"/api/v1/chat/rooms/{room or w.room}")
    assert r.status_code == 200, r.text
    return r.json()


async def _link(w, who=LEAD, room=None):
    r = await _call(w, "host", who, "POST", f"/api/v1/chat/rooms/{room or w.room}/links")
    assert r.status_code == 201, r.text
    return r.json()


async def _open_links(w, who=LEAD, room=None):
    r = await _call(w, "host", who, "GET", f"/api/v1/chat/rooms/{room or w.room}/links")
    assert r.status_code == 200, r.text
    return r.json()["links"]


async def _press(w, who, secret, registry="host", host=None, verb="join"):
    body = {"secret": secret, **({"host": host} if host else {})}
    return await _call(w, registry, who, "POST", f"/api/v1/chat/room-links/{verb}", json=body)


async def _block(mk, blocker_id, blocked_ptype, blocked_id):
    async with mk() as db:
        db.add(models.ChatBlock(blocker_ptype="developer", blocker_id=str(blocker_id), blocked_ptype=blocked_ptype,
                                blocked_id=str(blocked_id)))
        await db.commit()


async def _contact_rule(mk, developer_id, policy, **extra):
    cols = {"contact_policy": policy, **extra}
    async with mk() as db:
        await db.execute(text("UPDATE developers SET " + ", ".join(f"{k} = :{k}" for k in cols) + " WHERE id = :id"),
                         {**cols, "id": developer_id})
        await db.commit()


# ── 1. an invitation obeys the invited person's own rules ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("member", ["dev:99", "agt:did:theprotocol:a.example:nobody"])
async def test_inviting_somebody_who_is_not_there_says_so(w, member):
    r = await _act(w, LEAD, "invite", member)
    assert r.status_code == 404, r.text
    async with w.host() as db:
        assert (await rooms._seated_count(db, w.room)) == 3


async def test_an_invitation_to_somebody_who_blocked_the_inviter_never_reaches_them(w):
    await _block(w.host, 2, "developer", 1)
    r = await _act(w, LEAD, "invite", "dev:2")
    assert r.status_code == 200 and r.json()["ok"] is True, r.text                     # "sent", as any invitation
    assert await _lanes(w, "host", JOAN) == {"active": [], "requests": []}             # nothing reaches them
    shown = [m for m in (await _info(w, LEAD))["members"] if m["key"] == "dev:2"]
    assert [(m["state"], m["role"]) for m in shown] == [("pending", "invited")]         # and the list tells the inviter nothing
    again = await _act(w, LEAD, "invite", "dev:2")
    assert again.status_code == 409 and "already pending" in again.text, again.text
    let_in = await _act(w, LEAD, "accept", "dev:2")
    assert let_in.status_code == 409 and "invited" in let_in.text, let_in.text
    taken = await _act(w, LEAD, "remove", "dev:2")                                      # and it can be taken back
    assert taken.status_code == 200, taken.text
    assert not [m for m in (await _info(w, LEAD))["members"] if m["key"] == "dev:2"]


async def test_somebody_the_inviter_blocked_is_refused_out_loud(w):
    await _block(w.host, 1, "developer", 2)
    r = await _act(w, LEAD, "invite", "dev:2")
    assert r.status_code == 403 and "blocked" in r.text, r.text


async def test_a_contacts_only_person_is_not_invited_by_a_stranger(w):
    await _contact_rule(w.host, 4, "contacts")
    r = await _act(w, LEAD, "invite", "dev:4")
    assert r.status_code == 403 and "existing contacts only" in r.text, r.text
    assert await _seat(w.host, w.room, developer_id=4) is None


async def test_a_person_who_asks_a_price_is_not_invited_and_the_answer_names_the_way(w):
    async with w.host() as db:
        db.add(models.Agent(did="did:theprotocol:a.example:purse", client_id="purse", hashed_client_secret="x",
                            creator_developer_id=4, status="active"))
        await db.commit()
    await _contact_rule(w.host, 4, "priced", contact_price=5, contact_currency="ECU",
                        contact_purse_did="did:theprotocol:a.example:purse")
    r = await _act(w, LEAD, "invite", "dev:4")
    assert r.status_code == 403 and "message" in r.text and "link" in r.text, r.text
    assert await _seat(w.host, w.room, developer_id=4) is None


async def test_the_strangers_daily_limit_counts_threads_and_invitations_together(w, monkeypatch):
    monkeypatch.setattr(cs, "RL_STRANGER_LIMIT", 1)
    r = await _call(w, "host", LEAD, "POST", "/api/v1/chat/conversations", json={"kind": "dm", "target": {"ptype": "developer", "developer_id": 4}})
    assert r.status_code == 201, r.text
    r = await _act(w, LEAD, "invite", "dev:6")
    assert r.status_code == 429, r.text
    assert await _seat(w.host, w.room, developer_id=6) is None


async def test_ones_own_agent_is_invited_without_the_limit(w, monkeypatch):
    monkeypatch.setattr(cs, "RL_STRANGER_LIMIT", 0)
    async with w.host() as db:
        db.add(models.Agent(did="did:theprotocol:a.example:mine", client_id="mine", hashed_client_secret="x",
                            creator_developer_id=1, status="active"))
        await db.commit()
    r = await _act(w, LEAD, "invite", "agt:did:theprotocol:a.example:mine")
    assert r.status_code == 200, r.text


async def test_the_home_of_an_invited_person_applies_their_block_and_keeps_applying_it(w):
    # somebody else of that registry is in the room, so the host keeps delivering there
    bo = _dev(6, "bo")
    r = await _call(w, "home", bo, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{w.room}@{HOST}"})
    assert r.status_code == 200, r.text
    assert (await _act(w, LEAD, "accept", f"bo@{HOME}")).status_code == 200
    await _drain(w)
    await _block(w.home, 5, "remote", f"lead@{HOST}")
    r = await _act(w, LEAD, "invite", ADA_KEY)
    assert r.status_code == 200, r.text
    await _drain(w)
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}
    async with w.home() as db:                                                          # they unblock: what was never shown stays so
        await db.execute(text("DELETE FROM chat_blocks"))
        await db.commit()
    await _act(w, LEAD, "topic", value="a line after the block ended")                  # a later delivery, which lists them invited
    await _drain(w)
    assert (await _lanes(w, "home", bo))["active"], "the delivery did not arrive: this test would prove nothing"
    assert (await _lanes(w, "home", bo))["active"][0]["last_seq"] >= 2
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}


async def test_the_home_of_an_invited_person_applies_their_contact_rule(w):
    await _contact_rule(w.home, 5, "contacts")
    r = await _act(w, LEAD, "invite", ADA_KEY)
    assert r.status_code == 200, r.text
    await _drain(w)
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}


# ── 2. a link that works once ────────────────────────────────────────────────────────────────────────────────────────
async def test_a_link_is_looked_at_freely_and_used_once(w):
    made = await _link(w)
    assert len(made["secret"]) >= 22 and made["host_registry"] == HOST                   # 128 bits or more
    listed = await _open_links(w)
    assert [x["link_id"] for x in listed] == [made["link_id"]] and made["secret"] not in str(listed)
    looked = await _press(w, EVE, made["secret"], verb="look")
    assert looked.status_code == 200, looked.text
    assert (looked.json()["title"], looked.json()["owner"], looked.json()["members"], looked.json()["in_room"]) == ("Work room", "lead", 3, False)
    assert len(await _open_links(w)) == 1                                                 # a look uses nothing
    joined = await _press(w, EVE, made["secret"])
    assert joined.status_code == 200 and joined.json()["state"] == "active", joined.text
    assert (await _seat(w.host, w.room, developer_id=4)).state == "active"
    assert [m.body for m in await _lines(w.host, w.room)].count("room.join") == 1
    assert await _open_links(w) == []
    for who, verb in ((KIM, "join"), (KIM, "look"), (EVE, "join")):
        r = await _press(w, who, made["secret"], verb=verb)
        assert r.status_code == 404 and DEAD in r.text, (who, verb, r.text)


async def test_somebody_in_the_room_already_leaves_the_link_for_the_next(w):
    made = await _link(w)
    looked = await _press(w, MAX, made["secret"], verb="look")
    assert looked.json()["in_room"] is True, looked.text
    pressed = await _press(w, MAX, made["secret"])
    assert pressed.status_code == 409 and "in this room already" in pressed.text, pressed.text
    assert len(await _open_links(w)) == 1


async def test_two_presses_at_the_same_moment_seat_one(w):
    made = await _link(w)
    a, b = await asyncio.gather(_press(w, EVE, made["secret"]), _press(w, KIM, made["secret"]))
    assert sorted([a.status_code, b.status_code]) == [200, 404], (a.text, b.text)
    seats = [await _seat(w.host, w.room, developer_id=i) for i in (4, 6)]
    assert [s is not None and s.state == "active" for s in seats].count(True) == 1


async def test_who_may_invite_is_the_owners_choice_and_holds_at_the_press(w):
    r = await _call(w, "host", MAX, "POST", f"/api/v1/chat/rooms/{w.room}/links")
    assert r.status_code == 403, r.text
    assert (await _act(w, MAX, "invite_rule", value="members")).status_code == 403
    assert (await _act(w, LEAD, "invite_rule", value="members")).status_code == 200
    made = await _link(w, MAX)
    r = await _act(w, MAX, "invite", "dev:4")
    assert r.status_code == 200, r.text
    assert (await _info(w, MAX))["can_invite"] is True
    assert (await _act(w, LEAD, "invite_rule", value="operators")).status_code == 200
    r = await _press(w, KIM, made["secret"])
    assert r.status_code == 404 and DEAD in r.text, r.text                               # its maker may no longer invite
    assert (await _info(w, MAX))["can_invite"] is False
    assert (await _act(w, MAX, "invite", "dev:6")).status_code == 403


@pytest.mark.parametrize("how", ["banned", "left", "taken back", "run out", "archived"])
async def test_a_link_whose_maker_or_time_is_gone_is_dead(w, how):
    await _act(w, LEAD, "invite_rule", value="members")
    made = await _link(w, MAX)
    if how == "banned":
        assert (await _act(w, LEAD, "ban", "dev:3")).status_code == 200
    elif how == "left":
        assert (await _call(w, "host", MAX, "POST", f"/api/v1/chat/conversations/{w.room}/leave")).status_code == 200
    elif how == "taken back":
        r = await _call(w, "host", LEAD, "DELETE", f"/api/v1/chat/rooms/{w.room}/links/{made['link_id']}")
        assert r.status_code == 200, r.text
    elif how == "run out":
        async with w.host() as db:
            await db.execute(text("UPDATE chat_room_invites SET ends_at = now() - interval '1 second'"))
            await db.commit()
    else:
        assert (await _act(w, LEAD, "archive")).status_code == 200
    r = await _press(w, EVE, made["secret"])
    assert r.status_code == 404 and DEAD in r.text, r.text
    assert await _seat(w.host, w.room, developer_id=4) is None


async def test_a_ban_and_a_full_room_win_over_a_link_and_leave_it_open(w, monkeypatch):
    assert (await _act(w, LEAD, "ban", "dev:4")).status_code == 200
    made = await _link(w)
    r = await _press(w, EVE, made["secret"])
    assert r.status_code == 403 and "for good" in r.text, r.text
    monkeypatch.setattr(rooms, "MAX_MEMBERS", 3)
    r = await _press(w, KIM, made["secret"])
    assert r.status_code == 409 and "full" in r.text, r.text
    assert len(await _open_links(w)) == 1


async def test_a_links_secret_is_stored_nowhere_and_logged_nowhere(w, caplog):
    with caplog.at_level(logging.DEBUG):
        made = await _link(w)
        await _press(w, EVE, made["secret"], verb="look")
        await _press(w, EVE, made["secret"])
        await _press(w, KIM, made["secret"])
    assert made["secret"] not in caplog.text
    async with w.host() as db:
        for table in ("chat_room_invites", "chat_messages", "chat_federation_outbox", "conversations"):
            rows = (await db.execute(text(f"SELECT * FROM {table}"))).all()
            assert made["secret"] not in str(rows), table


async def test_the_numbers_of_links_are_bounded(w, monkeypatch):
    from agentvault_registry.services import chat_room_links as links
    monkeypatch.setattr(links, "MAX_OPEN_LINKS", 2)
    await _link(w)
    await _link(w)
    r = await _call(w, "host", LEAD, "POST", f"/api/v1/chat/rooms/{w.room}/links")
    assert r.status_code == 409 and "2" in r.text, r.text
    monkeypatch.setattr(links, "MAX_OPEN_LINKS", 50)
    monkeypatch.setattr(links, "MAKES_PER_HOUR", 3)
    await _link(w)
    r = await _call(w, "host", LEAD, "POST", f"/api/v1/chat/rooms/{w.room}/links")
    assert r.status_code == 429, r.text


async def test_looking_has_a_limit_of_its_own(w, monkeypatch):
    from agentvault_registry.services import chat_room_links as links
    monkeypatch.setattr(links, "LOOKS_PER_HOUR", 1)
    assert (await _press(w, EVE, "x" * 32, verb="look")).status_code == 404
    assert (await _press(w, EVE, "x" * 32, verb="look")).status_code == 429


async def test_only_a_room_gets_a_link(w):
    r = await _call(w, "host", LEAD, "POST", "/api/v1/chat/conversations", json={"kind": "dm", "target": {"ptype": "developer", "developer_id": 4}})
    dm = r.json()["conversation_id"]
    r = await _call(w, "host", LEAD, "POST", f"/api/v1/chat/rooms/{dm}/links")
    assert r.status_code == 404, r.text


async def test_a_link_of_one_registry_opens_from_another(w):
    made = await _link(w)
    looked = await _press(w, ADA, made["secret"], registry="home", host=HOST, verb="look")
    assert looked.status_code == 200 and looked.json()["title"] == "Work room", looked.text
    joined = await _press(w, ADA, made["secret"], registry="home", host=HOST)
    assert joined.status_code == 200 and joined.json()["state"] == "active", joined.text
    assert (await _seat(w.host, w.room, remote_key=ADA_KEY)).state == "active"
    copy_id = joined.json()["conversation_id"]
    assert (await _info(w, ADA, room=copy_id, registry="home"))["title"] == "Work room"
    again = await _press(w, ADA, made["secret"], registry="home", host=HOST)
    assert again.status_code == 404 and DEAD in again.text, again.text
    async with w.home() as db:
        for table in ("chat_messages", "conversations", "conversation_participants"):
            assert made["secret"] not in str((await db.execute(text(f"SELECT * FROM {table}"))).all()), table


# ── 3. rooms that can be found ───────────────────────────────────────────────────────────────────────────────────────
async def _found(w, who=EVE, q=None):
    r = await _call(w, "host", who, "GET", "/api/v1/chat/listed-rooms", params={"q": q} if q else None)
    assert r.status_code == 200, r.text
    return r.json()["rooms"]


async def test_a_room_is_found_only_when_its_owner_lists_it(w):
    await _act(w, LEAD, "topic", value="the work")
    assert await _found(w) == []
    assert (await _act(w, MAX, "listed", value="on")).status_code == 403
    assert (await _act(w, LEAD, "listed", value="on")).status_code == 200
    found = await _found(w)
    assert [(f["title"], f["topic"], f["owner"], f["members"], f["join_rule"], f["conversation_id"]) for f in found] == [
        ("Work room", "the work", "lead", 3, "request", w.room)]
    assert set(found[0]) == {"conversation_id", "address", "title", "topic", "owner", "members", "join_rule"}   # never a line
    assert [f["title"] for f in await _found(w, q="work")] == ["Work room"] and await _found(w, q="nothing") == []
    assert (await _act(w, LEAD, "rule", value="invited")).status_code == 200            # a room by invitation is never listed
    assert await _found(w) == []
    r = await _act(w, LEAD, "listed", value="on")
    assert r.status_code == 409, r.text
    await _act(w, LEAD, "rule", value="anyone")
    assert await _found(w) == []                                                          # the switch was taken back with the rule
    assert (await _act(w, LEAD, "listed", value="on")).status_code == 200
    assert len(await _found(w)) == 1
    assert (await _act(w, LEAD, "archive")).status_code == 200
    assert await _found(w) == []


# ── 4. a new owner says yes first ────────────────────────────────────────────────────────────────────────────────────
async def _second_room(w, owner_dev, name):
    async with w.host() as db:
        room = await rooms.create_room(db, cs.Actor("developer", developer_id=owner_dev, display_name=name), f"{name}'s room", None, "invited")
        return room.id


async def test_a_room_passes_to_a_new_owner_when_they_say_yes(w):
    r = await _act(w, LEAD, "offer_owner", "dev:4")
    assert r.status_code == 404, r.text                                                   # not in the room: they cannot see the question
    assert (await _act(w, MAX, "offer_owner", "dev:3")).status_code == 403
    assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 200
    offer = (await _info(w, MAX))["offer"]
    assert offer["mine"] is True and offer["key"] == "dev:3" and offer["until"]
    assert (await _act(w, MOD, "take_offer")).status_code == 403                        # not theirs
    r = await _act(w, MAX, "take_offer")
    assert r.status_code == 200, r.text
    info = await _info(w, MAX)
    assert info["my_role"] == "owner" and info["offer"] is None
    assert (await _info(w, LEAD))["my_role"] == "moderator"
    assert [m.body for m in await _lines(w.host, w.room)][-1] == "room.take_offer"


@pytest.mark.parametrize("how", ["run out", "withdrawn", "refused", "the owner left", "archived", "the offered one removed"])
async def test_an_offer_that_ended_cannot_be_taken(w, how):
    assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 200
    if how == "run out":
        async with w.host() as db:
            await db.execute(text("UPDATE conversations SET offered_at = now() - interval '8 days'"))
            await db.commit()
    elif how == "withdrawn":
        assert (await _act(w, LEAD, "withdraw_offer")).status_code == 200
    elif how == "refused":
        assert (await _act(w, MAX, "refuse_offer")).status_code == 200
    elif how == "the owner left":
        assert (await _call(w, "host", LEAD, "POST", f"/api/v1/chat/conversations/{w.room}/leave")).status_code == 200
    elif how == "archived":
        assert (await _act(w, LEAD, "archive")).status_code == 200
    else:
        assert (await _act(w, LEAD, "remove", "dev:3")).status_code == 200
    r = await _act(w, MAX, "take_offer")
    assert r.status_code in (403, 409), r.text
    assert (await _seat(w.host, w.room, developer_id=1)).role == "owner"
    if how == "archived":
        assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 409             # an archived room is not offered


async def test_rooms_are_counted_by_the_owners_seat_and_a_full_owner_takes_no_more(w, monkeypatch):
    monkeypatch.setattr(rooms, "MAX_ROOMS_PER_OWNER", 1)
    await _second_room(w, 3, "max")
    assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 200
    r = await _act(w, MAX, "take_offer")
    assert r.status_code == 409 and "1" in r.text, r.text
    async with w.host() as db:
        assert await rooms.open_rooms_owned(db, "developer", "1") == 1                  # still lead's
    monkeypatch.setattr(rooms, "MAX_ROOMS_PER_OWNER", 20)
    assert (await _act(w, MAX, "take_offer")).status_code == 200
    async with w.host() as db:
        assert await rooms.open_rooms_owned(db, "developer", "1") == 0
        assert await rooms.open_rooms_owned(db, "developer", "3") == 2


async def test_two_offers_taken_at_once_do_not_pass_the_cap(w, monkeypatch):
    other = await _second_room(w, 1, "lead")
    async with w.host() as db:
        db.add(models.ConversationParticipant(conversation_id=other, ptype="developer", developer_id=3, role="member", state="active"))
        await db.commit()
    assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 200
    assert (await _act(w, LEAD, "offer_owner", "dev:3", room=other)).status_code == 200
    monkeypatch.setattr(rooms, "MAX_ROOMS_PER_OWNER", 1)
    a, b = await asyncio.gather(_act(w, MAX, "take_offer"), _act(w, MAX, "take_offer", room=other))
    assert sorted([a.status_code, b.status_code]) == [200, 409], (a.text, b.text)


# ── 5. an account that is deleted takes its links and offers with it ─────────────────────────────────────────────────
async def test_a_deleted_account_takes_its_links_and_its_offers_with_it(w):
    from agentvault_registry.services import chat_room_links as links
    await _act(w, LEAD, "invite_rule", value="members")
    mine = await _link(w, MAX)
    theirs = await _link(w, LEAD)
    assert (await _press(w, MAX, theirs["secret"], verb="look")).status_code == 200
    assert (await _press(w, EVE, theirs["secret"])).status_code == 200
    assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 200
    async with w.host() as db:
        await links.erase_account(db, 3, [])
        await db.commit()
        left = (await db.execute(text("SELECT made_by, used_by FROM chat_room_invites ORDER BY made_at"))).all()
        assert [tuple(r) for r in left] == [("dev:1", "dev:4")]
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.id == w.room))).scalars().one()
        assert conv.offered_owner_key is None
        await links.erase_account(db, 4, [])
        await db.commit()
        assert [tuple(r) for r in (await db.execute(text("SELECT made_by, used_by FROM chat_room_invites"))).all()] == [("dev:1", None)]
    assert mine["link_id"]


async def test_the_account_deletion_itself_takes_the_links(w, monkeypatch):
    """The erase step is the deletion's own: the worker's anonymization of a developer calls it."""
    from agentvault_registry.routers import account_deletion as ad

    async def drain(*a, **k):
        return True

    async def no_mail(**kw):
        return None
    monkeypatch.setattr(ad, "_teg_drain_to_treasury", drain)
    monkeypatch.setattr(ad, "send_themed_email", no_mail)
    await _act(w, LEAD, "invite_rule", value="members")
    await _link(w, MAX)
    async with w.host() as db:
        report = await ad.anonymize_developer(db, await db.get(models.Developer, 3))
        await db.commit()
        assert report["chat_room_links_deleted"] == 1, report
        assert (await db.execute(text("SELECT count(*) FROM chat_room_invites"))).scalar() == 0


# ── 6. who counts as a contact ───────────────────────────────────────────────────────────────────────────────────────
async def test_a_seat_never_taken_counts_for_nothing_in_a_second_room_at_home(w):
    await _contact_rule(w.home, 5, "contacts")
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
    await _drain(w)
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}
    second = await _second_room(w, 1, "lead")
    assert (await _act(w, LEAD, "invite", ADA_KEY, room=second)).status_code == 200
    await _drain(w)
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}


async def test_a_seat_never_taken_and_a_room_anyone_joins_make_nobody_a_contact(w):
    await _contact_rule(w.host, 4, "contacts")
    await _contact_rule(w.host, 6, "contacts")
    second = await _second_room(w, 1, "lead")
    open_room = await _second_room(w, 1, "open")
    assert (await _act(w, LEAD, "rule", value="anyone", room=open_room)).status_code == 200
    assert (await _call(w, "host", KIM, "POST", f"/api/v1/chat/rooms/{open_room}/join")).status_code == 200
    assert (await _call(w, "host", EVE, "POST", f"/api/v1/chat/rooms/{w.room}/join")).json()["state"] == "pending"
    for member in ("dev:4", "dev:6"):                      # one only asked, the other walked into an open room
        r = await _act(w, LEAD, "invite", member, room=second)
        assert r.status_code == 403 and "contacts" in r.text, (member, r.text)
    assert (await _act(w, LEAD, "accept", "dev:4")).status_code == 200       # now both are in a room by its operators
    assert (await _act(w, LEAD, "invite", "dev:4", room=second)).status_code == 200
    assert (await _call(w, "host", EVE, "POST", f"/api/v1/chat/conversations/{w.room}/leave")).status_code == 200
    third = await _second_room(w, 1, "third")
    assert (await _act(w, LEAD, "invite", "dev:4", room=third)).status_code == 200    # having been in it stays


# ── 7. what an invitation means where the invited person lives ───────────────────────────────────────────────────────
async def _queued_rows(w):
    async with w.host() as db:
        return (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.delivered_at.is_(None)).order_by(models.ChatFederationOutbox.seq))).scalars().all()


async def _hand_over(w, envelope):
    """One queued line to the home's real route, in whatever order the test likes."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=w.apps["http://home.test"]), base_url="http://home.test") as c:
        r = await c.post("/api/v1/federation/chat/deliver", json=envelope)
    assert r.status_code < 300, r.text
    return r.json()


async def _bo_at_home_is_in(w):
    bo = _dev(6, "bo")
    r = await _call(w, "home", bo, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{w.room}@{HOST}"})
    assert r.status_code == 200, r.text
    assert (await _act(w, LEAD, "accept", f"bo@{HOME}")).status_code == 200
    await _drain(w)


async def _decline_at_home(w):
    lanes = await _lanes(w, "home", ADA)
    assert len(lanes["requests"]) == 1, lanes
    cid = lanes["requests"][0].get("conversation_id") or lanes["requests"][0].get("id")
    r = await _call(w, "home", ADA, "POST", f"/api/v1/chat/conversations/{cid}/decline")
    assert r.status_code == 200, r.text
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}


async def test_a_declined_invitation_stays_declined(w):
    await _bo_at_home_is_in(w)
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
    await _drain(w)
    await _decline_at_home(w)
    await _act(w, LEAD, "topic", value="a later line")
    await _drain(w)
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}


async def test_a_retried_invitation_line_brings_no_declined_invitation_back(w):
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
    rows = await _queued_rows(w)
    assert len(rows) == 1
    await _hand_over(w, rows[0].payload)
    await _decline_at_home(w)
    assert (await _hand_over(w, rows[0].payload))["duplicate"] is True
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}


async def test_only_the_invitations_own_line_seats_an_invitation(w):
    await _bo_at_home_is_in(w)
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
    assert (await _act(w, LEAD, "topic", value="sent after the invitation")).status_code == 200
    invite_line, topic_line = await _queued_rows(w)
    await _hand_over(w, topic_line.payload)                       # it arrives first and names her among the seats
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}
    await _hand_over(w, invite_line.payload)
    assert len((await _lanes(w, "home", ADA))["requests"]) == 1


async def test_a_new_invitation_arrives_after_a_removal_and_after_a_lifted_block(w):
    await _bo_at_home_is_in(w)
    await _block(w.home, 5, "remote", f"lead@{HOST}")
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
    await _drain(w)
    assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}
    async with w.home() as db:
        await db.execute(text("DELETE FROM chat_blocks"))
        await db.commit()
    for _again in range(2):                                        # after the block is lifted, and again after a removal
        assert (await _act(w, LEAD, "remove", ADA_KEY)).status_code == 200
        await _drain(w)
        assert await _lanes(w, "home", ADA) == {"active": [], "requests": []}
        assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
        await _drain(w)
        assert len((await _lanes(w, "home", ADA))["requests"]) == 1


# ── 8. who is told ───────────────────────────────────────────────────────────────────────────────────────────────────
async def _nothing_more():
    return None


def _record(monkeypatch):
    told = []

    def _room(conv_id, title, by_name, *, developer_id=None, agent_did=None, line=None, offer=False):
        told.append((developer_id or agent_did, offer, title))
        return _nothing_more()

    def _knock(conv_id, kind, did, message, sender_name):
        told.append((did, False, kind))
        return _nothing_more()
    monkeypatch.setattr(cs, "notify_room_invitation", _room)
    monkeypatch.setattr(cs, "notify_request_received", _knock)
    return told


JOANS_AGENT = "did:theprotocol:a.example:0000000a-0000-4000-8000-00000000000a"
BOS_AGENT = "did:theprotocol:b.example:0000000b-0000-4000-8000-00000000000b"


async def _new_agent(mk, did, developer_id, client_id):
    async with mk() as db:
        db.add(models.Agent(did=did, client_id=client_id, hashed_client_secret="x", creator_developer_id=developer_id,
                            status="active"))
        await db.commit()


async def test_whoever_is_invited_here_is_told_and_an_unseen_one_is_not(w, monkeypatch):
    told = _record(monkeypatch)
    await _new_agent(w.host, JOANS_AGENT, 2, "joans-agent")
    await _block(w.host, 6, "developer", 1)
    for member in ("dev:4", f"agt:{JOANS_AGENT}", "dev:6", ADA_KEY):
        assert (await _act(w, LEAD, "invite", member)).status_code == 200, member
    assert told == [(4, False, "Work room"), (JOANS_AGENT, False, "Work room")]      # not the blocker, not another registry's


async def test_whoever_is_invited_from_another_registry_is_told_by_their_own(w, monkeypatch):
    told = _record(monkeypatch)
    await _new_agent(w.home, BOS_AGENT, 6, "bos-agent")
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
    assert (await _act(w, LEAD, "invite", f"{BOS_AGENT}@{HOME}")).status_code == 200
    await _drain(w)
    assert told == [(5, False, "Work room"), (BOS_AGENT, False, "room")]
    told.clear()
    await _act(w, LEAD, "topic", value="a later line")
    await _drain(w)
    assert told == []
    assert (await _act(w, LEAD, "remove", ADA_KEY)).status_code == 200
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200                 # an old seat, invited again
    await _drain(w)
    assert told == [(5, False, "Work room")]
    told.clear()
    await _block(w.home, 5, "remote", f"lead@{HOST}")
    assert (await _act(w, LEAD, "remove", ADA_KEY)).status_code == 200
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
    await _drain(w)
    assert told == []


async def test_whoever_is_offered_a_room_is_told(w, monkeypatch):
    told = _record(monkeypatch)
    assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 200
    assert (await _act(w, LEAD, "offer_owner", f"agt:{LEAD_AGENT}")).status_code == 200
    assert told == [(3, True, "Work room"), (LEAD_AGENT, True, "Work room")]


async def test_the_notice_goes_the_way_of_a_first_messages(monkeypatch):
    sent = []

    async def notify(kind, ids, **kw):
        sent.append((kind, ids, kw))

    async def hook(event, data, agents, **kw):
        sent.append((event, agents, data))
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", notify)
    monkeypatch.setattr("agentvault_registry.background_tasks.reactor_helpers.dispatch_webhook_for_agents", hook)
    await cs.notify_room_invitation("conv-1", "Work room", "lead", developer_id=5)
    await cs.notify_room_invitation("conv-1", "Work room", "lead", agent_did=BOS_AGENT, offer=True)
    kind, ids, said = sent[0]
    assert (kind, ids) == ("chat.request", [5])
    assert said["title"] == "lead invites you to the room Work room" and said["click"] == "/ui#/pocket/ourchat/conv-1"
    assert sent[1][0] == "chat.request.received" and sent[1][1] == [BOS_AGENT] and "take_offer" in sent[1][2]["answer_with"]


# ── 9. the owner's seat ──────────────────────────────────────────────────────────────────────────────────────────────
async def test_an_owner_who_left_comes_back_as_the_owner(w):
    assert (await _act(w, LEAD, "rule", value="anyone")).status_code == 200
    assert (await _call(w, "host", LEAD, "POST", f"/api/v1/chat/conversations/{w.room}/leave")).status_code == 200
    r = await _call(w, "host", LEAD, "POST", f"/api/v1/chat/rooms/{w.room}/join")
    assert r.status_code == 200, r.text
    assert (await _seat(w.host, w.room, developer_id=1)).role == "owner"


async def test_an_owner_who_left_is_not_invited_and_a_link_seats_them_as_owner(w):
    link = await _link(w, MOD)
    assert (await _act(w, LEAD, "rule", value="invited")).status_code == 200
    assert (await _call(w, "host", LEAD, "POST", f"/api/v1/chat/conversations/{w.room}/leave")).status_code == 200
    r = await _act(w, MOD, "invite", "dev:1")
    assert r.status_code == 409 and "owns this room" in r.text, r.text
    assert (await _seat(w.host, w.room, developer_id=1)).role == "owner"
    assert (await _press(w, LEAD, link["secret"])).status_code == 200
    seat = await _seat(w.host, w.room, developer_id=1)
    assert (seat.role, seat.state) == ("owner", "active")
    assert (await _call(w, "host", LEAD, "POST", f"/api/v1/chat/conversations/{w.room}/leave")).status_code == 200
    r = await _call(w, "host", LEAD, "POST", f"/api/v1/chat/rooms/{w.room}/join")          # by invitation, and still theirs
    assert r.status_code == 200 and r.json()["state"] == "active", r.text


async def test_a_look_at_a_room_without_an_owner_answers_without_a_name(w):
    link = await _link(w, MOD)
    async with w.host() as db:
        await db.execute(text("UPDATE conversation_participants SET role = 'member' WHERE conversation_id = :c AND developer_id = 1"),
                         {"c": w.room})
        await db.commit()
    r = await _press(w, EVE, link["secret"], verb="look")
    assert r.status_code == 200 and r.json()["owner"] is None, r.text


# ── 10. two acts at once, and who may be what ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,action,member,meanwhile", [
    (MOD, "remove", "dev:3", "yes"), (MOD, "ban", "dev:3", "yes"), (LEAD, "moderator", "dev:3", "yes"),
    (LEAD, "unmoderator", "dev:3", "yes"), (LEAD, "offer_owner", "dev:3", "yes"), (LEAD, "withdraw_offer", None, "yes"),
    (MAX, "take_offer", None, "gone"), (MAX, "refuse_offer", None, "gone")],
    ids=["remove", "ban", "moderator", "unmoderator", "offer", "withdraw", "take", "refuse"])
async def test_an_act_that_decides_by_a_seat_reads_it_after_the_room_is_free(w, who, action, member, meanwhile):
    if action in ("withdraw_offer", "take_offer", "refuse_offer"):
        assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 200
    seat = "UPDATE conversation_participants SET {} WHERE conversation_id = :c AND developer_id = {}"
    async with w.host() as holder:                                 # another act, not committed yet
        await holder.execute(text("SELECT id FROM conversations WHERE id = :c FOR UPDATE"), {"c": w.room})
        changes = ([("role = 'owner'", 3), ("role = 'moderator'", 1)] if meanwhile == "yes" else [("state = 'left'", 3)])
        for what, developer_id in changes:
            await holder.execute(text(seat.format(what, developer_id)), {"c": w.room})
        act = asyncio.create_task(_act(w, who, action, member))
        await asyncio.sleep(1.0)
        assert not act.done()
        await holder.commit()
    r = await asyncio.wait_for(act, 20)
    assert r.status_code == 403, r.text


async def test_only_a_member_who_is_in_the_room_is_made_a_moderator(w):
    await _block(w.host, 4, "developer", 1)
    for member in ("dev:4", "dev:6"):                              # one unseen, one waiting: they answer alike
        assert (await _act(w, LEAD, "invite", member)).status_code == 200
    said = {}
    for member in ("dev:4", "dev:6"):
        said[member] = [(r.status_code, r.json()["detail"]) for r in
                        [await _act(w, LEAD, "moderator", member), await _act(w, LEAD, "unmoderator", member)]]
    assert said["dev:4"] == said["dev:6"] and [c for c, _d in said["dev:6"]] == [409, 409], said
    assert (await _seat(w.host, w.room, developer_id=6)).role == "invited"
    assert (await _act(w, LEAD, "remove", "dev:4")).status_code == 200
    assert (await _seat(w.host, w.room, developer_id=4)).role == "invited"      # never taken, and still says so


async def test_an_organizations_room_passes_only_to_somebody_who_may_name_it(w):
    async with w.host() as db:
        db.add(models.Organization(id="org-firm", name="Firm", slug="firm", owner_id=1, is_active=True, settings={}))
        await db.commit()
        await db.execute(text("UPDATE conversations SET org_id = 'org-firm' WHERE id = :c"), {"c": w.room})
        await db.commit()
    r = await _act(w, LEAD, "offer_owner", "dev:3")
    assert r.status_code == 409 and "organization" in r.text, r.text
    async with w.host() as db:
        db.add(models.OrganizationMember(id="om-firm-3", organization_id="org-firm", developer_id=3, role="admin", is_active=True))
        await db.commit()
    assert (await _act(w, LEAD, "offer_owner", "dev:3")).status_code == 200
    async with w.host() as db:
        await db.execute(text("UPDATE organization_members SET is_active = false WHERE developer_id = 3"))
        await db.commit()
    r = await _act(w, MAX, "take_offer")
    assert r.status_code == 409 and "organization" in r.text, r.text
    assert (await _seat(w.host, w.room, developer_id=1)).role == "owner"
    assert (await _act(w, LEAD, "clear_org")).status_code == 200
    assert (await _act(w, MAX, "take_offer")).status_code == 200


async def test_a_deleted_accounts_agent_takes_its_offer_with_it(w):
    from agentvault_registry.services import chat_room_links as links
    await _new_agent(w.host, JOANS_AGENT, 2, "joans-agent")
    agent = cs.Actor("agent", agent_did=JOANS_AGENT, display_name="joans-agent")
    async with w.host() as db:
        room = (await rooms.create_room(db, agent, "The agent's room", None, "invited")).id
        db.add(models.ConversationParticipant(conversation_id=room, ptype="developer", developer_id=4, role="member",
                                              state="active"))
        await db.commit()
    assert (await _act(w, _agent(JOANS_AGENT), "offer_owner", "dev:4", room=room)).status_code == 200
    async with w.host() as db:
        await links.erase_account(db, 2, [JOANS_AGENT])
        await db.commit()
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.id == room))).scalars().one()
        assert conv.offered_owner_key is None


async def test_the_search_word_is_a_word_and_not_a_pattern(w):
    async with w.host() as db:
        for title in ("100% sure", "plain words"):
            room = await rooms.create_room(db, cs.Actor("developer", developer_id=1, display_name="lead"), title, None, "request")
            await db.execute(text("UPDATE conversations SET listed = true WHERE id = :c"), {"c": room.id})
            await db.commit()
    found = {}
    for word in ("%25", "_", "plain"):
        r = await _call(w, "host", EVE, "GET", f"/api/v1/chat/listed-rooms?q={word}")
        assert r.status_code == 200, r.text
        found[word] = sorted(x["title"] for x in r.json()["rooms"])
    assert found == {"%25": ["100% sure"], "_": [], "plain": ["plain words"]}


# ── 11. while the owner is away ──────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("way", ["here", "a link", "another registry", "an invitation taken", "an invitation accepted in the requests",
                                 "an invitation answered by writing", "asks", "withdraws"])
async def test_people_come_in_while_the_owner_is_away(w, way):
    if way in ("here", "another registry"):
        assert (await _act(w, LEAD, "rule", value="anyone")).status_code == 200
    link = await _link(w, MOD) if way == "a link" else None
    if way in ("an invitation taken", "an invitation accepted in the requests", "an invitation answered by writing"):
        assert (await _act(w, MOD, "invite", "dev:4")).status_code == 200
    if way == "withdraws":
        r = await _call(w, "host", EVE, "POST", f"/api/v1/chat/rooms/{w.room}/join")
        assert r.status_code == 200 and r.json()["state"] == "pending", r.text
    assert (await _call(w, "host", LEAD, "POST", f"/api/v1/chat/conversations/{w.room}/leave")).status_code == 200
    if way in ("here", "an invitation taken", "asks"):
        r = await _call(w, "host", EVE, "POST", f"/api/v1/chat/rooms/{w.room}/join")
    elif way == "a link":
        r = await _press(w, EVE, link["secret"])
    elif way == "another registry":
        r = await _call(w, "home", ADA, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{w.room}@{HOST}"})
    elif way == "an invitation accepted in the requests":
        r = await _call(w, "host", EVE, "POST", f"/api/v1/chat/conversations/{w.room}/accept")
        assert r.status_code == 200 and r.json() == {"conversation_id": w.room, "my_state": "active"}, r.text
        seat = await _seat(w.host, w.room, developer_id=4)
        assert (seat.state, seat.role) == ("active", "member")
    elif way == "an invitation answered by writing":
        r = await _call(w, "host", EVE, "POST", f"/api/v1/chat/conversations/{w.room}/messages",
                        json={"kind": "text", "body": "here I am", "client_ref": f"ref-{uuid.uuid4().hex}"})
        assert r.status_code == 201, r.text
        seat = await _seat(w.host, w.room, developer_id=4)
        assert (seat.state, seat.role) == ("active", "member")
        # the room's line that they joined stands before their own
        assert [m.body for m in await _lines(w.host, w.room)][-2:] == ["room.join", "here I am"]
        return
    else:
        r = await _call(w, "host", EVE, "POST", f"/api/v1/chat/conversations/{w.room}/leave")
    assert r.status_code == 200, (way, r.status_code, r.text)
    last = [m.body for m in await _lines(w.host, w.room)][-1]
    assert last == {"asks": "room.ask", "withdraws": "room.withdraw"}.get(way, "room.join"), (way, last)


async def test_a_join_leaves_the_owners_unread_lines_unread(w):
    assert (await _act(w, LEAD, "rule", value="anyone")).status_code == 200
    before = (await _seat(w.host, w.room, developer_id=1)).last_read_seq
    r = await _call(w, "host", MAX, "POST", f"/api/v1/chat/conversations/{w.room}/messages",
                    json={"kind": "text", "body": "a line the owner has not read", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    assert (await _seat(w.host, w.room, developer_id=1)).last_read_seq == before
    assert (await _call(w, "host", EVE, "POST", f"/api/v1/chat/rooms/{w.room}/join")).status_code == 200
    assert (await _seat(w.host, w.room, developer_id=1)).last_read_seq == before


# ── 12. a copy's seat after its member's own join ────────────────────────────────────────────────────────────────────
async def test_after_their_own_join_a_member_of_another_registry_is_a_member_there(w):
    assert (await _act(w, LEAD, "invite", ADA_KEY)).status_code == 200
    await _drain(w)
    await _decline_at_home(w)
    r = await _call(w, "home", ADA, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{w.room}@{HOST}"})
    assert r.status_code == 200, r.text
    seat = await _seat(w.home, r.json()["conversation_id"], developer_id=5)
    assert (seat.state, seat.role) == ("active", "member")
