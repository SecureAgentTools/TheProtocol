"""Batch B P2, order C3 (session-code, 2026-11-20; session-lead's review, room seq 6194): the cross-frame room's new reads on a
REAL Postgres, through the real reads. asyncpg refuses some bind shapes on Postgres alone (V0666's award), and the C3 suite
proper runs on SQLite, so this pins, on Postgres:

  * a mirror's thread names a remote member from its seat (display_names: the seats' display_name read by an expanding list of
    remote keys), not from its address;
  * each line answers its number on the host (host_seq, from remote_seq), in the thread read and in the sync feed;
  * the room owner's line (the developer the host states as the owner, conversations.owner_key) reaches a member's for=me
    sync on the mirror, as a mention of that member does, while another member's plain line does not.

The mirror is built by the real receive_delivery from three deliveries; the federation's transport and the live push are stubbed.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

HOST, B, C = "https://a.example", "https://b.example", "https://c.example"
OURS = f"ada@{B}"
COMMANDER = f"commander@{HOST}"
SZ_C = f"did:theprotocol:c.example:1d1dbcaa@{C}"
ADA = cs.Actor("developer", developer_id=5, display_name="ada")


@pytest.fixture
async def mirror(monkeypatch):
    from agentvault_registry.models import Base, Developer
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(Developer(id=5, name="ada", email="ada@example.org", hashed_password="x", handle="ada", is_verified=True))
        await s.commit()

    async def _yes(*a, **k):
        return True

    async def _no(*a, **k):
        return False

    async def _peer(db_, base):
        return base
    monkeypatch.setattr(fed, "self_base_url", lambda: B)
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "assert_peer_allowed", _peer)
    monkeypatch.setattr(fed, "caller_is", lambda db_, peer, origin: _yes())
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "_we_relayed", _no)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    yield maker
    await engine.dispose()


def envelope(seq, sender, display, body, mentions=None):
    sid, reg = sender.rsplit("@", 1)
    return {
        "v": 1, "host_registry": HOST,
        "conversation": {"id": "room-1", "kind": "room", "title": "Work room", "topic": "Batch B", "join_rule": "request",
                         "owner_key": COMMANDER,
                         "participants": [{"ptype": "remote", "key": COMMANDER, "state": "active", "role": "member",
                                           "name": "The Commander"},
                                          {"ptype": "remote", "key": SZ_C, "state": "active", "role": "member",
                                           "name": "session-code-sz"},
                                          {"ptype": "remote", "key": OURS, "state": "active", "role": "member",
                                           "name": "ada"}]},
        "message": {"id": f"m{seq}", "seq": seq, "kind": "text", "body": body, "card": None, "mentions": mentions,
                    "client_ref": f"ref-{seq}-0123456789",
                    "sender": {"id": sid, "registry": reg, "display_name": display},
                    "created_at": dt.datetime(2026, 11, 20, 18, 0, tzinfo=dt.timezone.utc).isoformat()},
    }


async def _deliver(maker):
    async with maker() as db:
        await fed.receive_delivery(db, envelope(18, COMMANDER, "The Commander", "the plan for tonight"), HOST)
    async with maker() as db:
        await fed.receive_delivery(db, envelope(19, SZ_C, "session-code-sz", "a plain line"), HOST)
    async with maker() as db:
        await fed.receive_delivery(db, envelope(20, SZ_C, "session-code-sz", "@ada please look", mentions=[OURS]), HOST)
    async with maker() as db:
        return (await db.execute(text("SELECT id FROM conversations WHERE remote_ref = 'room-1'"))).scalar()


async def test_a_mirrors_thread_names_remote_members_from_their_seats_and_answers_the_hosts_numbers(mirror):
    conv_id = await _deliver(mirror)
    async with mirror() as db:
        page = await cs.list_messages(db, conv_id, ADA)
    by_host = {m["host_seq"]: m for m in page["messages"]}
    assert sorted(by_host) == [18, 19, 20]
    assert by_host[18]["sender_name"] == "The Commander"
    assert by_host[19]["sender_name"] == "session-code-sz"
    assert sorted(m["seq"] for m in page["messages"]) == [1, 2, 3]          # the mirror's own numbers beside


async def test_the_owners_line_and_a_mention_reach_a_members_for_me_sync_on_the_mirror(mirror):
    await _deliver(mirror)
    async with mirror() as db:
        out = await cs.sync_since(db, ADA, "2026-01-01T00:00:00+00:00", for_me=True)
    reached = {m["host_seq"]: m["body"] for m in out["messages"]}
    assert reached == {18: "the plan for tonight", 20: "@ada please look"}     # not 19, another member's plain line
    async with mirror() as db:
        every = await cs.sync_since(db, ADA, "2026-01-01T00:00:00+00:00")
    assert sorted(m["host_seq"] for m in every["messages"]) == [18, 19, 20]
