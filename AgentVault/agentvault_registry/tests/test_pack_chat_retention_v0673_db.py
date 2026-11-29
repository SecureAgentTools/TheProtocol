"""V0673 73-P3 (order gwo_b4e1adec0d5cb689912d1e6f; design 2 section 3.3, his answer 1, amendment 2), on a REAL PostgreSQL through the REAL chat retention sweep
(background_tasks/chat_retention_sweeper.sweep_once) and the real federation delivery and receive: an organization's retention.chat_message_days is a MAXIMUM for the rooms
it owns, and the rooms' copies on other registries keep the same window.

Pinned (the order's list): an owned room with a longer timer (or none) is cut to the pack's; a DM is untouched; a copy follows the host's window.
Beside them: a room's own SHORTER timer still wins (the window of a room is the shorter of its own timer and the pack's); another organization's room and a room with no
organization are not its rooms; shadow counts what it would delete and deletes nothing; the frame's off reads no pack; a removed pack lifts at once (the window is derived
at each sweep, never stored on the host); only an ENFORCED window travels to the copies, a copy keeps a shorter local timer, and a copy's pack window is cleared when the host
stops stating it (marked by retention_set_by, no migration).

RED before: the sweeper knew only a room's own timer, and the delivery carried no window.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import chat_retention_sweeper as sweeper  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import pack_rules  # noqa: E402

ORG, OTHER_ORG = "org-a", "org-b"
HOST, B = "https://a.example", "https://b.example"
NOW = dt.datetime.now(dt.timezone.utc)


def days_ago(n):
    return NOW - dt.timedelta(days=n, minutes=5)


def pack(days, mode="enforce"):
    return {"compliance_packs": {"supervisor": {"retention": {"chat_message_days": days, "mode": mode}}}}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Firm A", slug="firm-a", owner_id=1, is_active=True, settings=pack(7)))
        s.add(models.Organization(id=OTHER_ORG, name="Firm B", slug="firm-b", owner_id=2, is_active=True, settings={}))
        await s.commit()
    monkeypatch.setattr(sweeper, "async_session_factory", mk)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    yield mk
    await engine.dispose()


async def room(mk, cid, *, kind="org", org=ORG, hours=None, host=None):
    async with mk() as s:
        s.add(models.Conversation(id=cid, kind=kind, title=cid, org_id=org, created_by_ptype="developer", created_by_id="1", retention_hours=hours,
                                  host_registry=host, remote_ref=cid if host else None))
        await s.commit()


async def say(mk, cid, seq, age_days):
    async with mk() as s:
        s.add(models.ChatMessage(id=f"{cid}-{seq}", conversation_id=cid, seq=seq, sender_ptype="developer", sender_id="1", kind="text",
                                 body="x", client_ref=f"ref-{cid}-{seq}-012345", created_at=days_ago(age_days)))
        await s.commit()


async def left(mk, cid):
    async with mk() as s:
        return sorted(r[0] for r in (await s.execute(text("SELECT seq FROM chat_messages WHERE conversation_id = :c"), {"c": cid})).all())


async def set_settings(mk, org, settings):
    async with mk() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"), {"v": __import__("json").dumps(settings), "o": org})
        await s.commit()


async def test_an_owned_room_with_a_longer_timer_or_none_is_cut_to_the_packs_window(world):
    await room(world, "r-none")                       # no timer of its own
    await room(world, "r-30d", hours=720)              # a longer timer
    for cid in ("r-none", "r-30d"):
        await say(world, cid, 1, 10)                   # older than the pack's 7 days, inside the room's own 30
        await say(world, cid, 2, 3)                    # inside both
    out = await sweeper.sweep_once()
    assert await left(world, "r-none") == [2], "a room with no timer takes the pack's window"
    assert await left(world, "r-30d") == [2], "a longer timer is cut to the pack's"
    assert out["deleted"] >= 2 and out["pack"][ORG]["mode"] == "enforce"


async def test_a_room_keeps_its_own_shorter_timer(world):
    await room(world, "r-1d", hours=24)
    await say(world, "r-1d", 1, 2)                     # past its own 1 day, inside the pack's 7
    await say(world, "r-1d", 2, 0)                     # today
    await sweeper.sweep_once()
    assert await left(world, "r-1d") == [2], "the window of a room is the shorter of its own timer and the pack's"


async def test_a_direct_thread_is_untouched(world):
    await room(world, "dm-1", kind="dm", org=None)
    await room(world, "dm-org", kind="dm", org=ORG)    # even one that names the organization is a direct thread
    for cid in ("dm-1", "dm-org"):
        await say(world, cid, 1, 40)
    await sweeper.sweep_once()
    assert await left(world, "dm-1") == [1] and await left(world, "dm-org") == [1]


async def test_other_rooms_are_not_the_organizations(world):
    await room(world, "b-room", org=OTHER_ORG)         # another organization's room, no pack
    await room(world, "free", org=None, kind="room")   # a room no organization owns
    await room(world, "copy", kind="room", org=ORG, host=HOST)   # a COPY of a room another registry hosts: the host's window, not ours
    for cid in ("b-room", "free", "copy"):
        await say(world, cid, 1, 40)
    await sweeper.sweep_once()
    assert await left(world, "b-room") == [1] and await left(world, "free") == [1] and await left(world, "copy") == [1]


async def test_shadow_counts_and_deletes_nothing(world):
    await set_settings(world, ORG, pack(7, mode="shadow"))
    await room(world, "r-s")
    await say(world, "r-s", 1, 10)
    await say(world, "r-s", 2, 1)
    out = await sweeper.sweep_once()
    assert await left(world, "r-s") == [1, 2], "shadow deletes nothing"
    assert out["pack"][ORG] == {"mode": "shadow", "hours": 168, "pack": "supervisor", "would_delete": 1}, out["pack"]


async def test_the_frames_off_reads_no_pack_and_a_removed_pack_lifts_at_once(world, monkeypatch):
    await room(world, "r-off")
    await say(world, "r-off", 1, 10)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    out = await sweeper.sweep_once()
    assert await left(world, "r-off") == [1] and not out.get("pack")
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    await set_settings(world, ORG, {})                 # the pack is removed
    out = await sweeper.sweep_once()
    assert await left(world, "r-off") == [1], "with the pack gone nothing is cut: the window was never stored on the room"


async def test_a_deleted_message_goes_with_its_edits(world):
    await room(world, "r-e")
    await say(world, "r-e", 1, 10)
    async with world() as s:
        s.add(models.ChatMessageEdit(id="e1", message_id="r-e-1", conversation_id="r-e", rev=1, kind="edit", body_before="old",
                                     actor_ptype="developer", actor_id="1"))
        await s.commit()
    await sweeper.sweep_once()
    async with world() as s:
        assert (await s.execute(text("SELECT count(*) FROM chat_message_edits"))).scalar_one() == 0


# ── the window on the copies ─────────────────────────────────────────────────────────────────────

async def test_the_window_a_room_states_is_the_enforced_one_of_a_hosted_room_only(world):
    await room(world, "r-w")
    await room(world, "dm-w", kind="dm", org=ORG)
    await room(world, "copy-w", kind="room", org=ORG, host=HOST)
    async with world() as s:
        for cid, want in (("r-w", 168), ("dm-w", None), ("copy-w", None)):
            conv = await s.get(models.Conversation, cid)
            assert await pack_rules.pack_window_hours(s, conv) == want, cid
    await set_settings(world, ORG, pack(7, mode="shadow"))
    async with world() as s:
        assert await pack_rules.pack_window_hours(s, await s.get(models.Conversation, "r-w")) is None, "a shadow window never travels"


async def test_the_delivery_carries_the_window_and_a_room_without_one_carries_none(world):
    await room(world, "r-d", kind="room")
    async with world() as s:
        conv = await s.get(models.Conversation, "r-d")
        msg = models.ChatMessage(id="m1", conversation_id="r-d", seq=1, sender_ptype="developer", sender_id="1", kind="text", body="x", client_ref="ref-d-1-0123456789")
        env = fed.message_envelope(conv, msg, "d1", [], None, window=168)
        assert env["conversation"].get("pack_retention_hours") == 168
        assert fed.message_envelope(conv, msg, "d1", [], None)["conversation"].get("pack_retention_hours") is None


def envelope(seq, window="absent"):
    c = {"id": "room-1", "kind": "room", "title": "Work room", "topic": "t", "join_rule": "request", "owner_key": f"commander@{HOST}",
         "participants": [{"ptype": "remote", "key": f"commander@{HOST}", "state": "active", "role": "member", "name": "The Commander"},
                          {"ptype": "remote", "key": f"ada@{B}", "state": "active", "role": "member", "name": "ada"}]}
    if window != "absent":
        c["pack_retention_hours"] = window
    return {"v": 1, "host_registry": HOST, "conversation": c,
            "message": {"id": f"m{seq}", "seq": seq, "kind": "text", "body": "a line", "card": None, "mentions": [], "client_ref": f"ref-{seq}-0123456789",
                        "sender": {"id": "commander", "registry": HOST, "display_name": "The Commander"},
                        "created_at": dt.datetime(2026, 11, 20, 18, 0, tzinfo=dt.timezone.utc).isoformat()}}


@pytest.fixture
async def copy_side(world, monkeypatch):
    async def _yes(*a, **k):
        return True

    async def _no(*a, **k):
        return False

    async def _peer(db_, base):
        return base
    async with world() as s:                           # the copy's own member (the key ada@B names a developer of THIS registry)
        s.add(models.Developer(id=5, name="ada", email="ada@example.org", hashed_password="x", handle="ada", is_verified=True))
        await s.commit()
    monkeypatch.setattr(fed, "self_base_url", lambda: B)
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "assert_peer_allowed", _peer)
    monkeypatch.setattr(fed, "caller_is", lambda db_, peer, origin: _yes())
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "_we_relayed", _no)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    return world


async def copy_row(mk):
    async with mk() as s:
        return (await s.execute(text("SELECT retention_hours, retention_set_by FROM conversations WHERE remote_ref = 'room-1'"))).one()


async def test_a_copy_follows_the_hosts_window_and_drops_it_when_the_host_stops_stating_it(copy_side):
    async with copy_side() as db:
        await fed.receive_delivery(db, envelope(1, window=168), HOST)
    hours, by = await copy_row(copy_side)
    assert hours == 168 and str(by).startswith("pack:"), "the copy keeps the host's window, marked as a pack's"
    async with copy_side() as db:
        await fed.receive_delivery(db, envelope(2, window=72), HOST)
    assert (await copy_row(copy_side))[0] == 72, "the host's window changes: the copy follows"
    async with copy_side() as db:
        await fed.receive_delivery(db, envelope(3, window=None), HOST)
    hours, by = await copy_row(copy_side)
    assert hours is None and by is None, "the host stops stating it: the copy's pack window is cleared"


async def test_an_older_host_that_states_no_window_changes_nothing_on_a_copy(copy_side):
    async with copy_side() as db:
        await fed.receive_delivery(db, envelope(1), HOST)
    assert (await copy_row(copy_side)) == (None, None)


async def test_a_copy_keeps_a_shorter_local_timer_and_never_clears_one_it_did_not_set(copy_side):
    async with copy_side() as db:
        await fed.receive_delivery(db, envelope(1), HOST)
    async with copy_side() as s:
        await s.execute(text("UPDATE conversations SET retention_hours = 24, retention_set_by = 'dev:5' WHERE remote_ref = 'room-1'"))
        await s.commit()
    async with copy_side() as db:
        await fed.receive_delivery(db, envelope(2, window=168), HOST)
    assert (await copy_row(copy_side)) == (24, "dev:5"), "a shorter timer of the copy's own stays"
    async with copy_side() as db:
        await fed.receive_delivery(db, envelope(3, window=None), HOST)
    assert (await copy_row(copy_side)) == (24, "dev:5"), "a timer the host's window did not set is never cleared by its silence"


async def test_the_hosts_queued_delivery_states_the_window_through_the_real_enqueue(world, monkeypatch):
    """The host's side end to end: a room an organization owns, a remote seat on another registry, a line: the queued delivery states the enforced window; with the
    pack in shadow, or removed, it states none."""
    monkeypatch.setattr(fed, "self_base_url", lambda: HOST)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db_: None)
    await room(world, "r-q", kind="room")
    async with world() as s:
        s.add(models.ConversationParticipant(conversation_id="r-q", ptype="remote", remote_key=f"ada@{B}", state="active", role="member"))
        await s.commit()

    async def queued(n):
        async with world() as s:
            conv = await s.get(models.Conversation, "r-q")
            msg = models.ChatMessage(id=f"mq{n}", conversation_id="r-q", seq=n, sender_ptype="developer", sender_id="1", kind="text", body="x",
                                     client_ref=f"ref-q-{n}-0123456789")
            s.add(msg)
            await s.flush()
            assert await fed.enqueue_delivery(s, conv, msg, "d1") == 1
            await s.commit()
        async with world() as s:
            return (await s.execute(text("SELECT payload FROM chat_federation_outbox WHERE seq = :n"), {"n": n})).scalar_one()["conversation"]["pack_retention_hours"]
    assert await queued(1) == 168
    await set_settings(world, ORG, pack(7, mode="shadow"))
    assert await queued(2) is None
    await set_settings(world, ORG, {})
    assert await queued(3) is None
