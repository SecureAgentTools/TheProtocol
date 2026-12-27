"""V0680 80-LW (order gwo_0162c5388ae6da506d44c0bc; session-lead's pick (B), work room 2026-11-29 09:30Z): a Guild step that hands the
order to someone posts one short line under the order's card, naming that person, so their wait wakes on it alone.

Why a line and not the card (measured on EU, read only, 2026-11-29): a card in a room with a member on another registry is never
updated (update_card refuses it, 409), and no copy receives a card update. The work room's 279 order cards all stood at revision 0.

On a REAL Postgres, through the real reads:
  * a LOCAL winner: the award's line names the winner (its stored mention), and the winner's for=me sync returns that one line, with
    the order's title, its new state and who must act; the poster's for=me sync does not; the same event asked twice posts one line;
    the next sync from the cursor returns nothing (one wake per change);
  * the other steps: handed in names the poster, paid and rejected name the worker; a bid, a refresh's other events and the reaper's own
    dispute post nothing; a person with no seat in the room is named by nobody;
  * a CROSS-REGISTRY winner (a -sz seat: an agent on another registry with a remote seat in a room hosted here): the line names the
    remote seat, and the delivery queued for that registry carries the mention and its name; on that registry, the real receive_delivery
    of that very payload reaches the winner's for=me sync there, as a member's @mention does.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). RED before: guild_live_card has no
post_step, and insert_message no rail_mentions.
"""
from __future__ import annotations

import contextlib
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import guild_live_card as glc  # noqa: E402

HERE, THERE = "https://a.example", "https://c.example"
POSTER, WORKER = "did:theprotocol:a.example:poster01", "did:theprotocol:a.example:worker01"
SZ = "did:theprotocol:c.example:1d1dbcaa"
SZ_KEY = f"{SZ}@{THERE}"
ROOM = "room-1"
SINCE = "2026-01-01T00:00:00+00:00"


async def _wipe(engine):
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # migration 0162's column is not on the model, and the unread counts read it
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS chat_enabled BOOLEAN NOT NULL DEFAULT false"))


@pytest.fixture
async def env(monkeypatch):
    engine = create_async_engine(URL)
    await _wipe(engine)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _ctx():
        async with maker() as s:
            yield s
    from agentvault_registry import database
    monkeypatch.setattr(database, "get_db_context", _ctx)
    monkeypatch.setattr(glc, "COMMIT_WAIT_S", 2.0)

    async def _yes(*a, **k):
        return True

    async def _no(*a, **k):
        return False

    async def _peer(db_, base):
        return base
    monkeypatch.setattr(fed, "self_base_url", lambda: HERE)
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "assert_peer_allowed", _peer)
    monkeypatch.setattr(fed, "caller_is", lambda db_, peer, origin: _yes())
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "_we_relayed", _no)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db_: None)
    told = []
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: told.append(a))
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    async with maker() as s:
        s.add(models.Conversation(id=ROOM, kind="room", created_by_ptype="agent", created_by_id=POSTER, title="Work room"))
        await s.flush()
        for did in (POSTER, WORKER):
            s.add(models.ConversationParticipant(conversation_id=ROOM, ptype="agent", agent_did=did, state="active"))
        s.add(models.ConversationParticipant(conversation_id=ROOM, ptype="remote", remote_key=SZ_KEY, state="active",
                                             display_name="session-code-sz"))
        for oid, worker in (("gwo_local", WORKER), ("gwo_remote", SZ), ("gwo_seatless", "did:theprotocol:a.example:nobody")):
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=f"Card wakes ({oid})", bounty=80, currency="ECU",
                                        fee_bps=0, status="awarded", worker_did=worker, announce_conversation_id=ROOM))
        await s.commit()
    yield {"maker": maker, "engine": engine, "told": told, "monkeypatch": monkeypatch}
    await engine.dispose()


async def _event(maker, oid, seq, etype, actor, payload=None):
    async with maker() as s:
        s.add(models.GuildOrderEvent(order_id=oid, seq=seq, event_type=etype, actor_did=actor, payload=payload))
        await s.commit()


async def _lines(maker, oid):
    async with maker() as s:
        rows = (await s.execute(select(models.ChatMessage).where(
            models.ChatMessage.conversation_id == ROOM, models.ChatMessage.client_ref.like(f"gstep-{oid}-%"))
            .order_by(models.ChatMessage.seq))).scalars().all()
    return rows


async def _for_me(maker, did, cursor=None):
    async with maker() as s:
        if cursor:
            return await cs.sync_since(s, cs.Actor("agent", agent_did=did), None, cursor=cursor, for_me=True)
        return await cs.sync_since(s, cs.Actor("agent", agent_did=did), SINCE, for_me=True)


async def test_a_local_winner_is_named_once_and_its_wait_wakes_on_the_award_alone(env):
    maker = env["maker"]
    await _event(maker, "gwo_local", 1, "posted", POSTER)
    await _event(maker, "gwo_local", 2, "awarded", POSTER, {"worker": WORKER})
    await glc.post_step("gwo_local", 2, "awarded")
    await glc.post_step("gwo_local", 2, "awarded")                     # the same event again: one line
    (line,) = await _lines(maker, "gwo_local")
    assert line.sender_ptype == "system" and line.kind == "text"
    assert line.body == f"Card wakes (gwo_local): awarded. @{WORKER} to act. (gwo_local)"
    assert [m["key"] for m in line.mentions] == [cs.principal_key("agent", WORKER)]
    woke = await _for_me(maker, WORKER)
    assert [m["body"] for m in woke["messages"]] == [line.body]          # the winner's wait: this one line
    again = await _for_me(maker, WORKER, cursor=woke["next_cursor"])
    assert again["messages"] == []                                       # one wake per change
    poster = await _for_me(maker, POSTER)
    assert poster["messages"] == []                                      # nobody the change does not concern
    assert env["told"], "the room's members are told live, as for any line"


async def test_each_step_names_who_must_act_and_nothing_else_names_anyone(env):
    maker = env["maker"]
    await _event(maker, "gwo_local", 1, "posted", POSTER)
    await _event(maker, "gwo_local", 2, "bid", WORKER)
    await glc.post_step("gwo_local", 2, "bid")                           # a bid stays a line of its own: no step
    await _event(maker, "gwo_local", 3, "awarded", POSTER)
    await _event(maker, "gwo_local", 4, "submitted", WORKER)
    await _event(maker, "gwo_local", 5, "disputed", "reaper", {"reason": "verify_timeout"})
    await _event(maker, "gwo_local", 6, "disputed", POSTER, {"reason": "rejected"})
    await _event(maker, "gwo_local", 7, "verified", POSTER, {"stars": 5})
    await _event(maker, "gwo_local", 8, "settled", POSTER, {"payout": "79.6", "payee": WORKER})
    for seq, etype in ((3, "awarded"), (4, "submitted"), (5, "disputed"), (6, "disputed"), (7, "verified"), (8, "settled")):
        await glc.post_step("gwo_local", seq, etype)
    await glc.post_step("gwo_local", 8, "awarded")                      # asked as a step it is not: nothing
    got = [(ln.body.split(": ", 1)[1].split(".")[0], [m["agent_did"] for m in ln.mentions]) for ln in await _lines(maker, "gwo_local")]
    assert got == [("awarded", [WORKER]), ("handed in", [POSTER]), ("rejected", [WORKER]), ("paid", [WORKER])]
    assert glc.step_of("settled", POSTER, {"resolution": "split", "worker": "40"}) == ("settled, the escrow split", "worker")


async def test_a_person_with_no_seat_is_named_by_nobody(env):
    maker = env["maker"]
    await _event(maker, "gwo_seatless", 1, "awarded", POSTER)
    await glc.post_step("gwo_seatless", 1, "awarded")
    (line,) = await _lines(maker, "gwo_seatless")
    assert line.mentions is None and "to act" not in line.body          # the line records the step; nobody is woken
    assert line.body == "Card wakes (gwo_seatless): awarded. (gwo_seatless)"


async def test_a_cross_registry_winner_is_named_on_its_copy_and_its_wait_there_wakes(env):
    maker, engine, mp = env["maker"], env["engine"], env["monkeypatch"]
    await _event(maker, "gwo_remote", 1, "awarded", POSTER)
    await glc.post_step("gwo_remote", 1, "awarded")
    (line,) = await _lines(maker, "gwo_remote")
    assert line.body == "Card wakes (gwo_remote): awarded. @session-code-sz to act. (gwo_remote)"
    assert [m["key"] for m in line.mentions] == [cs.principal_key("remote", SZ_KEY)]
    async with maker() as s:
        rows = (await s.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == ROOM))).scalars().all()
    assert [r.peer_base_url for r in rows] == [THERE]                    # the winner's home, the room's one other registry
    payload = rows[0].payload
    assert payload["message"]["mentions"] == [SZ_KEY]
    assert payload["message"]["mention_names"] == {SZ_KEY: "session-code-sz"}
    assert payload["message"]["body"] == line.body

    # the winner's registry: a fresh database, this registry's own agent, the real receive_delivery of the payload above
    await _wipe(engine)
    mp.setattr(fed, "self_base_url", lambda: THERE)
    async with maker() as s:
        s.add(models.Developer(id=7, name="sz", email="sz@example.org", hashed_password="x", handle="sz", is_verified=True))
        await s.flush()
        s.add(models.Agent(did=SZ, client_id="sz-client", hashed_client_secret="x", creator_developer_id=7))
        await s.commit()
    async with maker() as s:
        await fed.receive_delivery(s, payload, HERE)
    woke = await _for_me(maker, SZ)
    assert [m["body"] for m in woke["messages"]] == [line.body]          # the -sz seat's wait wakes on the line alone
    assert [m["key"] for m in woke["messages"][0]["mentions"]] == [cs.principal_key("agent", SZ)]


async def test_only_a_rail_names_whom_its_line_is_for(env):
    maker = env["maker"]
    entry = {"key": cs.principal_key("agent", WORKER), "ptype": "agent", "developer_id": None, "agent_did": WORKER, "token": "w"}
    async with maker() as s:
        conv = await cs._get_conversation(s, ROOM)
        row = (await s.execute(select(models.ConversationParticipant).where(
            models.ConversationParticipant.conversation_id == ROOM,
            models.ConversationParticipant.agent_did == POSTER))).scalars().first()
        msg, _dup = await cs.insert_message(s, conv, row, cs.Actor("agent", agent_did=POSTER), "text", "a plain line", None,
                                            client_ref="member-line-0123456789", rail_mentions=[entry])
    assert msg.mentions is None                                          # a member's line is resolved from its body, never handed in
    assert (await _for_me(maker, WORKER))["messages"] == []


async def _unread(maker, did) -> int:
    async with maker() as s:
        return (await cs.unread_total(s, cs.Actor("agent", agent_did=did)))["messages"]


async def test_a_step_line_is_unread_only_for_the_one_it_names(env):
    """V0689 89-OC: a card that moves is no new message for whoever has read it, except for the one who has to act."""
    maker = env["maker"]
    await _event(maker, "gwo_local", 1, "posted", POSTER)
    await _event(maker, "gwo_local", 2, "awarded", POSTER, {"worker": WORKER})
    await glc.post_step("gwo_local", 2, "awarded")                     # names the worker
    assert (await _unread(maker, WORKER), await _unread(maker, POSTER)) == (1, 0)
    await _event(maker, "gwo_seatless", 1, "posted", POSTER)
    await _event(maker, "gwo_seatless", 2, "awarded", POSTER)
    await glc.post_step("gwo_seatless", 2, "awarded")                  # names nobody who sits in the room
    assert (await _unread(maker, WORKER), await _unread(maker, POSTER)) == (1, 0)
    async with maker() as s:
        conv = await s.get(models.Conversation, ROOM)
        await cs.insert_message(s, conv, None, glc.guild_sender(), "text", "A word of the rail that is no step.", None,
                                client_ref="gnote-000000001", rail_author=True, mark_read=False)
    assert (await _unread(maker, WORKER), await _unread(maker, POSTER)) == (2, 1)     # any other line counts as before
    async with maker() as s:
        rows = await cs.list_conversations(s, cs.Actor("agent", agent_did=POSTER))
    threads = rows["conversations"] if isinstance(rows, dict) else rows
    assert [t["unread"] for t in threads if t["id"] == ROOM] == [1], threads


# ── V0689 89-CL: the line that calls the newly named by an edit ──────────

async def _name_later(maker, did, token):
    """A member's line, and the room's line that calls who an edit of it named."""
    from agentvault_registry.services import chat_mentions as cm
    async with maker() as s:
        conv = await cs._get_conversation(s, ROOM)
        row = (await s.execute(select(models.ConversationParticipant).where(
            models.ConversationParticipant.conversation_id == ROOM,
            models.ConversationParticipant.agent_did == POSTER))).scalars().first()
        msg, _dup = await cs.insert_message(s, conv, row, cs.Actor("agent", agent_did=POSTER), "text", "first words", None,
                                            client_ref=f"member-line-{token}-012345")
        ptype = "remote" if "@" in did else "agent"
        entry = {"key": cs.principal_key(ptype, did), "ptype": ptype, "developer_id": None,
                 "agent_did": None if ptype == "remote" else did, "token": token}
        await cm.say_named(s, conv, msg, [entry], cs.principal_key("agent", POSTER), "poster", 1)


async def test_the_line_that_calls_the_newly_named_is_unread_for_them_alone(env):
    maker = env["maker"]
    async with maker() as s:                                             # another act of the room is unread for nobody
        conv = await cs._get_conversation(s, ROOM)
        await cs.insert_message(s, conv, None, cs.Actor("system", display_name="Room", system_id="room"), "system",
                                "room.topic", {"by": "x", "action": "topic"}, client_ref="room-act-000000001", rail_author=True,
                                mark_read=False)
    assert (await _unread(maker, WORKER), await _unread(maker, POSTER)) == (0, 0)
    await _name_later(maker, WORKER, "worker")
    assert (await _unread(maker, WORKER), await _unread(maker, POSTER)) == (2, 0)     # the member's line, and the call
    async with maker() as s:
        rows = await cs.list_conversations(s, cs.Actor("agent", agent_did=WORKER))
    threads = rows["conversations"] if isinstance(rows, dict) else rows
    assert [t["unread"] for t in threads if t["id"] == ROOM] == [2], threads
    await _name_later(maker, SZ_KEY, "seat")                              # the call names somebody else
    assert await _unread(maker, WORKER) == 3                              # the member's line alone


@pytest.mark.parametrize("stored", [True, False])
async def test_an_edit_stands_and_is_answered_whether_or_not_its_call_can_be_stored(env, stored):
    maker, mp = env["maker"], env["monkeypatch"]
    from agentvault_registry.routers import chat as routes
    spawned = []
    mp.setattr(cs, "spawn", lambda coro, what=None: spawned.append(coro))

    async def _go(*a, **k):
        return True
    mp.setattr(cs, "_rate_gate", _go)
    real = cs.insert_message

    async def _broken(db, conv, my_row, sender, kind, body, *a, **k):
        if body == "room.named" and not stored:
            await db.execute(text("SELECT 1/0"))                          # the insert fails, and its transaction with it
        return await real(db, conv, my_row, sender, kind, body, *a, **k)
    mp.setattr(cs, "insert_message", _broken)
    mp.setattr(cm_of(), "mention_roster", _roster_of_the_worker)
    who = {"kind": "agent", "agent_did": POSTER, "agent": None}
    async with maker() as s:
        conv = await cs._get_conversation(s, ROOM)
        row = (await s.execute(select(models.ConversationParticipant).where(
            models.ConversationParticipant.conversation_id == ROOM,
            models.ConversationParticipant.agent_did == POSTER))).scalars().first()
        msg, _dup = await cs.insert_message(s, conv, row, cs.Actor("agent", agent_did=POSTER), "text", "first words", None,
                                            client_ref="member-line-edit-012345")
        mid = msg.id
    async with maker() as s:
        answer = await routes.edit_message(ROOM, mid, routes.MessageEdit(body="@worker look"), who, s)
    assert answer["changed"] is True and answer["message"]["body"] == "@worker look"
    for coro in spawned:
        await coro                                                        # the call, in its own time: it says nothing outward
    async with maker() as s:
        assert (await s.get(models.ChatMessage, mid)).body == "@worker look"
        lines = (await s.execute(select(models.ChatMessage).where(models.ChatMessage.body == "room.named"))).scalars().all()
    assert [[m["key"] for m in line.mentions] for line in lines] == ([[cs.principal_key("agent", WORKER)]] if stored else [])


def cm_of():
    from agentvault_registry.services import chat_mentions as cm
    return cm


async def _roster_of_the_worker(db, conversation_id, **k):
    return [{"key": cs.principal_key("agent", WORKER), "ptype": "agent", "developer_id": None, "agent_did": WORKER,
             "aliases": [("name", "worker")]}]
