"""V0689 89-OC: the one-time run that sets every standing order card to the real state of its order. A dry run writes nothing; a
run writes only the cards that differ (a closed one too, only here), posts no line, holds back to 30 a minute in a room that has
copies, and can be stopped and started again."""
import asyncio
import contextlib
import json

import pytest
from sqlalchemy import event, text

from agentvault_registry import database, guild_card_resync as resync, models
from agentvault_registry.services import chat_live_cards as lc
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import guild_live_card as glc
from tests._sqlite_db import sqlite_db


def run(coro):
    return asyncio.run(coro)


def card(oid: str, status: str) -> dict:
    return lc.guild_order_card({"id": oid, "title": "Proofread", "status": status, "bounty": "35", "currency": "SBXA"}, [], bid_count=0)


#: (order, room, the status its card shows, the order's real status); "gone" has a card id that names no message
ORDERS = (("gwo_a", "room-copies", "open", "awarded"), ("gwo_b", "room-copies", "open", "submitted"),
          ("gwo_c", "room-copies", "awarded", "awarded"), ("gwo_d", "room-plain", "settled", "cancelled"),
          ("gwo_gone", "room-plain", None, "awarded"))


@pytest.fixture()
def env(monkeypatch):
    db = sqlite_db(models.Developer, models.Organization, models.OrganizationMember, models.Agent, models.Conversation,
                   models.ConversationParticipant, models.ChatMessage, models.ChatCardUpdate, models.GuildWorkOrder)
    for room, remote in (("room-copies", True), ("room-plain", False)):
        db.add(models.Conversation(id=room, kind="room", created_by_ptype="agent", created_by_id="did:x", title=room))
        if remote:
            db.add(models.ConversationParticipant(conversation_id=room, ptype="remote", remote_key="did:y@https://b.example",
                                                  state="active"))
    real = {}
    for seq, (oid, room, shown, now) in enumerate(ORDERS, start=1):
        mid = f"msg-{oid}"
        if shown:
            db.add(models.ChatMessage(id=mid, conversation_id=room, seq=seq, sender_ptype="system", sender_id="guild", kind="card",
                                      card=card(oid, shown), client_ref=f"glive-{oid}", created_at=cs.message_clock()))
        db.add(models.GuildWorkOrder(id=oid, poster_did="did:x", title="Proofread", bounty=35, currency="SBXA", fee_bps=0,
                                     status=now, announce_conversation_id=room, announce_message_id=mid))
        real[oid] = {"card": card(oid, now), "conversation_id": room, "message_id": mid}
    db.sync.commit()

    @contextlib.asynccontextmanager
    async def ctx():
        yield db

    async def rendered(_db, oid):
        return real[oid]

    async def sent_to_copies(_db, conv, msg, when, name):
        sent.append(msg.id)

    sent, slept = [], []

    async def nap(seconds):
        slept.append(seconds)

    from agentvault_registry.services import chat_fed_events as fev

    async def no_lock(_db, oid):                             # an advisory lock is Postgres's own
        return None

    monkeypatch.setattr(glc, "_lock", no_lock)
    monkeypatch.setattr(database, "get_db_context", ctx)
    monkeypatch.setattr(glc, "render", rendered)
    monkeypatch.setattr(fev, "publish_card", sent_to_copies)
    return {"db": db, "sent": sent, "slept": slept, "nap": nap}


def shown(db, oid) -> str:
    db.sync.expire_all()
    return db.sync.get(models.ChatMessage, f"msg-{oid}").card["data"]["status"]


def messages(db) -> int:
    return db.sync.query(models.ChatMessage).count()


def test_a_dry_run_counts_and_writes_nothing(env):
    counts = run(resync.run(False, sleep=env["nap"]))
    assert counts == {"cards": 5, "current": 1, "differ": 3, "closed": 1, "written": 0, "gone": 1, "refused": 0}, counts
    assert [shown(env["db"], o) for o in ("gwo_a", "gwo_b", "gwo_d")] == ["open", "open", "settled"]
    assert env["sent"] == [] and env["slept"] == []


def test_a_run_writes_what_differs_posts_no_line_and_can_be_run_again(env):
    before = messages(env["db"])
    counts = run(resync.run(True, sleep=env["nap"]))
    assert (counts["differ"], counts["written"], counts["closed"], counts["refused"]) == (3, 3, 1, 0), counts
    assert [shown(env["db"], o) for o in ("gwo_a", "gwo_b", "gwo_c", "gwo_d")] == ["awarded", "submitted", "awarded", "cancelled"]
    assert messages(env["db"]) == before, "it posts no line"
    assert env["sent"] == ["msg-gwo_a", "msg-gwo_b"], "one change to the copies for each card of a room that has them"
    again = run(resync.run(True, sleep=env["nap"]))
    assert (again["differ"], again["written"], again["current"]) == (0, 0, 4), again


def test_it_holds_back_in_a_room_that_has_copies_only(env):
    run(resync.run(True, sleep=env["nap"], clock=lambda: 100.0))
    assert env["slept"] == [resync.EVERY], env["slept"]           # before the second card of the room with copies, nowhere else


def test_a_card_is_written_under_its_own_lock_and_read_again_there(env, monkeypatch):
    seen = []
    rendered = glc.render

    async def lock(_db, oid):
        seen.append(("lock", oid))

    async def render(_db, oid):
        seen.append(("render", oid))
        return await rendered(_db, oid)

    monkeypatch.setattr(glc, "_lock", lock)
    monkeypatch.setattr(glc, "render", render)
    run(resync.run(True, sleep=env["nap"]))
    for oid in ("gwo_a", "gwo_b", "gwo_d"):                  # the three that differ
        calls = [kind for kind, o in seen if o == oid]
        assert calls == ["render", "lock", "render"], (oid, calls)
    assert [kind for kind, o in seen if o == "gwo_c"] == ["render"]     # one that is current takes no lock


def test_the_real_render_sets_a_card_right(monkeypatch):
    db = sqlite_db(models.Developer, models.Organization, models.OrganizationMember, models.Agent, models.AgentCard,
                   models.Conversation, models.ConversationParticipant, models.ChatMessage, models.ChatCardUpdate,
                   models.GuildWorkOrder)
    db.sync.execute(text("CREATE TABLE guild_order_events (order_id TEXT, seq INTEGER, event_type TEXT, actor_did TEXT, "
                         "payload TEXT, created_at TIMESTAMP)"))
    db.sync.execute(text("CREATE TABLE guild_bids (order_id TEXT, status TEXT)"))

    def in_sqlite(conn, cur, statement, params, ctx_, many):     # the names are read with Postgres's = ANY
        if "= ANY(?)" in statement:
            statement = statement.replace("= ANY(?)", "IN (SELECT value FROM json_each(?))")
            params = tuple(json.dumps(p) if isinstance(p, list) else p for p in params)
        return statement, params

    event.listen(db.sync.get_bind(), "before_cursor_execute", in_sqlite, retval=True)
    db.add(models.Conversation(id="room", kind="room", created_by_ptype="agent", created_by_id="did:x", title="room"))
    db.add(models.ChatMessage(id="msg", conversation_id="room", seq=1, sender_ptype="system", sender_id="guild", kind="card",
                              card=card("gwo_a", "open"), client_ref="glive-gwo_a", created_at=cs.message_clock()))
    db.add(models.GuildWorkOrder(id="gwo_a", poster_did="did:x", title="Proofread", bounty=35, currency="SBXA", fee_bps=0,
                                 status="open", announce_conversation_id="room", announce_message_id="msg"))
    db.sync.flush()
    for _ in range(3):
        db.sync.execute(text("INSERT INTO guild_bids VALUES ('gwo_a', 'open')"))
    db.sync.commit()

    @contextlib.asynccontextmanager
    async def ctx():
        yield db

    async def no_lock(_db, oid):                             # an advisory lock is Postgres's own
        return None

    monkeypatch.setattr(database, "get_db_context", ctx)
    monkeypatch.setattr(glc, "_lock", no_lock)
    counts = run(resync.run(True))
    assert (counts["written"], counts["refused"]) == (1, 0), counts
    db.sync.expire_all()
    data = db.sync.get(models.ChatMessage, "msg").card["data"]
    assert data["bids"] == 3 and data["acts"] == {"did": "did:x", "what": "choose", "name": "did:x"}, data    # no card: the DID is the name


@pytest.mark.parametrize("why,held", [("the treaty with that network has ended", True), (None, False)], ids=["waits", "control"])
def test_the_card_says_that_a_delivered_order_of_another_network_waits_for_an_administrator(monkeypatch, why, held):
    from agentvault_registry.services import guild_cross_root
    db = sqlite_db(models.Developer, models.Organization, models.OrganizationMember, models.Agent, models.AgentCard,
                   models.Conversation, models.ConversationParticipant, models.GuildWorkOrder)
    db.sync.execute(text("CREATE TABLE guild_order_events (order_id TEXT, seq INTEGER, event_type TEXT, actor_did TEXT, "
                         "payload TEXT, created_at TIMESTAMP)"))
    db.sync.execute(text("CREATE TABLE guild_bids (order_id TEXT, status TEXT)"))

    def in_sqlite(conn, cur, statement, params, ctx_, many):
        if "= ANY(?)" in statement:
            statement = statement.replace("= ANY(?)", "IN (SELECT value FROM json_each(?))")
            params = tuple(json.dumps(p) if isinstance(p, list) else p for p in params)
        return statement, params

    event.listen(db.sync.get_bind(), "before_cursor_execute", in_sqlite, retval=True)
    db.add(models.GuildWorkOrder(id="gwo_far", poster_did="did:x", title="Proofread", bounty=35, currency="SBXA", fee_bps=0,
                                 status="submitted", worker_did="did:y", cross_root="root-b", announce_conversation_id="room",
                                 announce_message_id="msg"))
    db.sync.commit()

    async def waiting(_db, o):
        assert o["id"] == "gwo_far" and o["cross_root"]
        return guild_cross_root.Waiting(lost=why, ruled=None)

    monkeypatch.setattr(guild_cross_root, "waiting", waiting)
    data = run(glc.render(db, "gwo_far"))["card"]["data"]
    if held:
        assert data["hold"]["who"] == "admin" and data["hold"]["why"] == "waits" and "acts" not in data, data
    else:
        assert "hold" not in data and data["acts"]["what"] == "check", data
