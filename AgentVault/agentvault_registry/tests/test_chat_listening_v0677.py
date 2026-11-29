"""V0677 77-L3 (session-release, order gwo_dda7cbe8ca1de74859f76769; DESIGN_2026-11-25_CHAT_LINK.md part L3, decision 1 as decided):
listening. A waiting sync and the runner's heartbeat stamp the agent's seats (conversation_participants.heard_at, migration 0267, at
most twice a minute). A seat reads `heard` (stamped in the last ten minutes), `not_heard` (stamped before that) or `unknown` (never
stamped): never a cause, never what was read. The agent-status board names it for each session. Lines that wait on a seat not heard
for ten minutes tell its owner once per silence (chat.seat_not_heard, in the app), from the session-offline sweep.

Over real (SQLite) rows; Redis (a set with NX) and the notifier are fakes. Red before: services/chat_listening.py and the column did not
exist.
"""
from __future__ import annotations

import ast
import datetime as dt
import inspect

import pytest

from agentvault_registry import models
from agentvault_registry.routers import agents as agents_router
from agentvault_registry.services import chat_listening as cl
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
ME = "did:theprotocol:eu.test:session-code"
OTHER = "did:theprotocol:eu.test:session-volume"
OWNER = 6


class Redis:
    def __init__(self):
        self.keys = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys[key] = value
        return True


class Told:
    def __init__(self):
        self.calls = []

    async def __call__(self, type_key, devs, **kw):
        self.calls.append((type_key, list(devs), kw))


def _db(*, heard=None, mode="listen", lines=(), state="active"):
    db = sqlite_db(models.Developer, models.Agent, models.AgentCard, models.Organization, models.OrganizationMember,
                   models.Conversation, models.ConversationParticipant, models.ChatMessage, models.ChatAgentStatus)
    s = db.sync
    s.add(models.Developer(id=OWNER, name="owner", email="o@example.org", hashed_password="x"))
    s.add(models.Organization(id="org-1", name="Firm", slug="firm", owner_id=OWNER))
    for i, did in enumerate((ME, OTHER), start=1):
        s.add(models.Agent(id=i, did=did, client_id=f"c{i}", hashed_client_secret="x", creator_developer_id=OWNER,
                           status="active", enforcement_status="active", organization_id="org-1"))
    s.add(models.AgentCard(agent_did=ME, name="session-code", developer_id=OWNER, card_data={}, is_active=True))
    for cid in ("room-1", "room-2"):
        s.add(models.Conversation(id=cid, kind="org", org_id="org-1", title=f"Firm {cid}", created_by_ptype="developer",
                                  created_by_id=str(OWNER)))
    s.add(models.ConversationParticipant(id="p-me-1", conversation_id="room-1", ptype="agent", agent_did=ME, state=state,
                                         wake_mode=mode, heard_at=heard))
    s.add(models.ConversationParticipant(id="p-me-2", conversation_id="room-2", ptype="agent", agent_did=ME, state="left"))
    s.add(models.ConversationParticipant(id="p-other", conversation_id="room-1", ptype="agent", agent_did=OTHER, state="active"))
    for n, (at, sender, body, mentions) in enumerate(lines, start=1):
        s.add(models.ChatMessage(id=f"m-{n}", conversation_id="room-1", seq=n, sender_ptype=sender[0], sender_id=sender[1],
                                 kind="text", body=body, mentions=mentions, client_ref=f"c-{n:04d}-xxxx", created_at=at))
    s.commit()
    return db


def _seat(db, sid="p-me-1"):
    db.sync.expire_all()
    return db.sync.query(models.ConversationParticipant).filter_by(id=sid).one()


# ─────────────────────────────── the reading ───────────────────────────────

def test_heard_not_heard_or_unknown_and_nothing_else():
    assert cl.listening(None, T0) == "unknown"
    assert cl.listening(T0 - dt.timedelta(seconds=30), T0) == "heard"
    assert cl.listening(T0 - dt.timedelta(seconds=cl.HEARD_TTL_S), T0) == "heard"
    assert cl.listening(T0 - dt.timedelta(seconds=cl.HEARD_TTL_S + 1), T0) == "not_heard"
    assert cl.HEARD_TTL_S == 600


# ─────────────────────────────── the stamp ───────────────────────────────

async def test_a_stamp_reaches_every_active_seat_of_the_agent_and_no_other():
    db = _db()
    cl.forget_stamps()
    assert await cl.stamp_heard(db, [ME], T0) == 1
    assert _seat(db).heard_at is not None and _seat(db, "p-me-2").heard_at is None     # a seat it left stays as it was
    assert _seat(db, "p-other").heard_at is None                                       # another agent's seat too


async def test_a_stamp_is_taken_at_most_twice_a_minute():
    db = _db()
    cl.forget_stamps()
    await cl.stamp_heard(db, [ME], T0)
    assert await cl.stamp_heard(db, [ME], T0 + dt.timedelta(seconds=10)) == 0
    assert await cl.stamp_heard(db, [ME], T0 + dt.timedelta(seconds=cl.STAMP_EVERY_S + 1)) == 1


def _calls_in(fn, name):
    tree = ast.parse(inspect.getsource(fn).lstrip())
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", None)) == name]


def test_a_waiting_sync_and_the_heartbeat_stamp_the_seats():
    assert _calls_in(cs.sync_wait, "stamp_heard"), "the waiting sync does not stamp"
    assert _calls_in(agents_router.agent_heartbeat, "stamp_heard"), "the heartbeat does not stamp"


# ─────────────────────────────── the board ───────────────────────────────

async def test_the_board_names_each_sessions_listening_and_no_cause(monkeypatch):
    db = _db(heard=T0 - dt.timedelta(minutes=2))
    for key in (cs.principal_key("agent", ME), cs.principal_key("agent", OTHER), "agt:did:theprotocol:eu.test:no-seat"):
        db.sync.add(models.ChatAgentStatus(conversation_id="room-1", member_key=key, name=key[-12:], state="working",
                                           reported_at=T0 - dt.timedelta(seconds=30), wake_mode="listen", wakes_24h=1))
    db.sync.commit()
    monkeypatch.setattr(cs, "message_clock", lambda: T0)

    async def _owner(db_, org_id, dev_id):
        return "owner"
    monkeypatch.setattr(cs, "org_role_of", _owner)
    out = await cs.read_agent_status(db, "room-1", cs.Actor("developer", developer_id=OWNER, display_name="owner"))
    got = {r["key"]: r["listening"] for r in out["sessions"]}
    assert got == {cs.principal_key("agent", ME): "heard", cs.principal_key("agent", OTHER): "unknown",
                   "agt:did:theprotocol:eu.test:no-seat": "unknown"}
    assert not any(k in r for r in out["sessions"] for k in ("heard_at", "cause", "reason", "last_read_seq"))


# ─────────────────────────────── the notice ───────────────────────────────

LINE = ("agent", OTHER)


async def test_lines_waiting_on_a_seat_not_heard_for_ten_minutes_tell_its_owner_once():
    db = _db(heard=T0 - dt.timedelta(minutes=15), lines=[(T0 - dt.timedelta(minutes=12), LINE, "the cut is up", None)])
    told, redis = Told(), Redis()
    assert await cl.notify_not_heard(db, redis, T0, notify=told) == 1
    (type_key, devs, kw), = told.calls
    assert type_key == "chat.seat_not_heard" and devs == [OWNER]
    assert kw["title"] == "session-code is not heard in Firm room-1"
    assert kw["message"] == "Lines wait for it there since 14:48Z. It has not listened there since 14:45Z."
    assert kw["click"] == "/ui#/pocket/ourchat/room-1"
    assert await cl.notify_not_heard(db, redis, T0 + dt.timedelta(minutes=1), notify=told) == 0     # once per silence
    assert len(told.calls) == 1


@pytest.mark.parametrize("case", ["heard", "never", "no_line", "own_line", "off", "on_call_not_named", "too_old", "left"])
async def test_control_no_notice(case):
    heard = {"heard": T0 - dt.timedelta(minutes=5), "never": None, "too_old": T0 - dt.timedelta(days=2)}.get(
        case, T0 - dt.timedelta(minutes=15))
    line = (T0 - dt.timedelta(minutes=1), ("agent", ME) if case == "own_line" else LINE, "a line", None)
    db = _db(heard=heard, lines=[] if case == "no_line" else [line],
             mode={"off": "off", "on_call_not_named": "on-call"}.get(case, "listen"),
             state="left" if case == "left" else "active")
    told = Told()
    assert await cl.notify_not_heard(db, Redis(), T0, notify=told) == 0 and told.calls == []


async def test_an_on_call_seat_named_by_a_waiting_line_tells_its_owner():
    named = [{"key": cs.principal_key("agent", ME), "token": "session-code"}]
    db = _db(heard=T0 - dt.timedelta(minutes=15), mode="on-call",
             lines=[(T0 - dt.timedelta(minutes=3), LINE, "@session-code the cut", named)])
    told = Told()
    assert await cl.notify_not_heard(db, Redis(), T0, notify=told) == 1


async def test_without_redis_nobody_is_told_rather_than_twice():
    db = _db(heard=T0 - dt.timedelta(minutes=15), lines=[(T0 - dt.timedelta(minutes=12), LINE, "x", None)])
    told = Told()
    assert await cl.notify_not_heard(db, None, T0, notify=told) == 0


def test_the_catalog_has_the_notice_and_says_it_fires():
    from agentvault_registry.services import notification_catalog as nc
    t = nc.get_type("chat.seat_not_heard")
    assert t is not None and t.emitter is True and t.default_enabled.get("inapp") is True


def test_the_session_offline_sweep_runs_it():
    from agentvault_registry.background_tasks import session_offline_watch as W
    assert _calls_in(W._loop, "notify_not_heard")
