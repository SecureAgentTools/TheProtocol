"""V0677 77-L2 (session-release, order gwo_c7678e83a389e54c5bebdcc5; DESIGN_2026-11-25_CHAT_LINK.md part L2, decision 2 as decided):
wake rules on the seat: a gather window, a wake budget per hour, quiet hours (UTC).

The rules sit on the seat (conversation_participants.wake_rules, migration 0266) beside its wake mode and are set through the existing
PUT .../wake under its existing rule (a member its own; the room's owner anyone's, signed in), with the console's names and bounds
(77-LA): gather_seconds 0..3600, budget_per_hour 1..120, quiet_hours "HH:MM-HH:MM" (UTC). An agent's `for=me` feed applies them:

  * a seat holding lines answers EMPTY with its cursor unchanged (`held_until` says when it may wake), so a held line is never dropped
    and never returned twice: it arrives with the next wake, whichever seat's line brings that wake;
  * ten lines inside a gather window are one wake (all ten, at the window's end);
  * a budget of two wakes an hour holds the third and delivers it with the next wake;
  * quiet hours hold every line until they end;
  * the room owner's line and an approval card pass all three;
  * a waiting sync sleeps until `held_until` and answers then; the live hook does not fire in quiet hours or on a spent budget.

Red before: services/chat_wake_rules.py, the seat's columns and the setter's rule fields did not exist.
"""
from __future__ import annotations

import datetime

import pytest

from agentvault_registry import models
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import chat_wake_rules as wr
from tests._sqlite_db import sqlite_db

UTC = datetime.timezone.utc
ME = "did:theprotocol:eu.test:session-code"
OWNER_DEV = 6
CONV = "room-org-1"
OTHER_CONV = "room-org-2"
T0 = datetime.datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


# ─────────────────────────────── the rules, pure ───────────────────────────────

def test_the_bounds_are_the_consoles():
    assert wr.clean({"gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": "22:00-07:00"}) == \
        {"gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": "22:00-07:00"}
    assert wr.clean({"gather_seconds": 0}) == {"gather_seconds": 0}
    for bad, field in (({"gather_seconds": 3601}, "gather_seconds"), ({"gather_seconds": -1}, "gather_seconds"),
                       ({"budget_per_hour": 0}, "budget_per_hour"), ({"budget_per_hour": 121}, "budget_per_hour"),
                       ({"budget_per_hour": True}, "budget_per_hour"), ({"quiet_hours": "22-07"}, "quiet_hours"),
                       ({"quiet_hours": "24:00-07:00"}, "quiet_hours"), ({"quiet_hours": "07:00-07:00"}, "quiet_hours")):
        with pytest.raises(ValueError) as e:
            wr.clean(bad)
        assert field in str(e.value)


def test_a_change_names_only_what_it_changes_and_null_clears():
    old = {"gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": None}
    assert wr.merge(old, {"budget_per_hour": 6}) == {"gather_seconds": 60, "budget_per_hour": 6, "quiet_hours": None}
    assert wr.merge(old, {"gather_seconds": None}) == {"gather_seconds": None, "budget_per_hour": 12, "quiet_hours": None}
    assert wr.merge(None, {}) == {"gather_seconds": None, "budget_per_hour": None, "quiet_hours": None}


@pytest.mark.parametrize("now, end", [
    (datetime.datetime(2026, 11, 27, 23, 0, tzinfo=UTC), datetime.datetime(2026, 11, 28, 7, 0, tzinfo=UTC)),
    (datetime.datetime(2026, 11, 27, 6, 59, tzinfo=UTC), datetime.datetime(2026, 11, 27, 7, 0, tzinfo=UTC)),
    (datetime.datetime(2026, 11, 27, 7, 0, tzinfo=UTC), None),
    (datetime.datetime(2026, 11, 27, 12, 0, tzinfo=UTC), None),
])
def test_quiet_hours_cross_midnight(now, end):
    assert wr.quiet_until("22:00-07:00", now) == end


def test_quiet_hours_within_a_day():
    assert wr.quiet_until("13:00-14:00", datetime.datetime(2026, 11, 27, 13, 30, tzinfo=UTC)) == \
        datetime.datetime(2026, 11, 27, 14, 0, tzinfo=UTC)
    assert wr.quiet_until("13:00-14:00", datetime.datetime(2026, 11, 27, 14, 30, tzinfo=UTC)) is None


def test_when_a_seat_may_wake():
    r = {"gather_seconds": 60, "budget_per_hour": 2, "quiet_hours": None}
    first = T0
    assert wr.due_at(r, [], first, T0 + datetime.timedelta(seconds=10), passing=False) == T0 + datetime.timedelta(seconds=60)
    log = [(T0 - datetime.timedelta(minutes=50)).timestamp(), (T0 - datetime.timedelta(minutes=10)).timestamp()]
    assert wr.due_at(r, log, first, T0 + datetime.timedelta(seconds=90), passing=False) == T0 + datetime.timedelta(minutes=10)
    assert wr.due_at(r, log, first, T0, passing=True) == T0                     # the owner's line or an approval: now
    assert wr.due_at(None, log, first, T0, passing=False) == T0                 # no rules: now, as before


# ─────────────────────────────── the feed ───────────────────────────────

def _db(rules=None, *, other_rules=None, mode="listen"):
    db = sqlite_db(models.Developer, models.Agent, models.Organization, models.Conversation,
                   models.ConversationParticipant, models.ChatMessage, models.ChatApproval)
    s = db.sync
    s.add(models.Developer(id=OWNER_DEV, name="owner", email="o@example.org", hashed_password="x"))
    s.add(models.Organization(id="org-1", name="Firm", slug="firm", owner_id=OWNER_DEV))
    for cid, r in ((CONV, rules), (OTHER_CONV, other_rules)):
        s.add(models.Conversation(id=cid, kind="org", org_id="org-1", title=cid, created_by_ptype="developer",
                                  created_by_id=str(OWNER_DEV)))
        s.add(models.ConversationParticipant(id=f"p-{cid}", conversation_id=cid, ptype="agent", agent_did=ME, state="active",
                                             wake_mode=mode, wake_rules=r))
    s.commit()
    return db


def _line(db, n, at, *, conv=CONV, sender=("agent", "did:theprotocol:eu.test:someone"), card=None, mentions=None):
    db.sync.add(models.ChatMessage(id=f"m-{conv}-{n}", conversation_id=conv, seq=n, sender_ptype=sender[0], sender_id=sender[1],
                                   mentions=mentions,
                                   kind="card" if card else "text", body=None if card else f"@all line {n}", card=card,
                                   client_ref=f"c-{conv}-{n:04d}-xx", created_at=at))
    db.sync.commit()


def _clock(monkeypatch, at):
    monkeypatch.setattr(cs, "message_clock", lambda: at)


async def _feed(db, cursor=None):
    if cursor:
        return await cs.sync_since(db, cs.Actor("agent", agent_did=ME), None, cursor=cursor, for_me=True)
    return await cs.sync_since(db, cs.Actor("agent", agent_did=ME), (T0 - datetime.timedelta(hours=1)).isoformat(), for_me=True)


def _seat_log(db, conv=CONV):
    db.sync.expire_all()
    return db.sync.query(models.ConversationParticipant).filter_by(conversation_id=conv, agent_did=ME).one().wake_log or []


async def test_ten_lines_inside_a_gather_window_are_one_wake(monkeypatch):
    db = _db({"gather_seconds": 60})
    for i in range(10):
        _line(db, i + 1, T0 + datetime.timedelta(seconds=i * 3))
    _clock(monkeypatch, T0 + datetime.timedelta(seconds=40))
    held = await _feed(db)
    assert held["messages"] == [] and held["held_until"] == (T0 + datetime.timedelta(seconds=60)).isoformat()
    assert held["next_cursor"] == held["plain_cursor"]                    # nothing moved past: nothing dropped
    _clock(monkeypatch, T0 + datetime.timedelta(seconds=61))
    out = await _feed(db, held["next_cursor"])
    assert [m["seq"] for m in out["messages"]] == list(range(1, 11)) and "held_until" not in out
    assert len(_seat_log(db)) == 1                                         # one wake


async def test_a_budget_of_two_holds_the_third_and_delivers_it_with_the_next_wake(monkeypatch):
    db = _db({"budget_per_hour": 2})
    cursor = None
    for n in (1, 2):
        _line(db, n, T0 + datetime.timedelta(minutes=n))
        _clock(monkeypatch, T0 + datetime.timedelta(minutes=n, seconds=30))
        out = await _feed(db, cursor)
        assert [m["seq"] for m in out["messages"]] == [n]
        cursor = out["next_cursor"]
    _line(db, 3, T0 + datetime.timedelta(minutes=3))
    _clock(monkeypatch, T0 + datetime.timedelta(minutes=3, seconds=30))
    held = await _feed(db, cursor)
    assert held["messages"] == [] and held["next_cursor"] == cursor          # held, not dropped
    assert held["held_until"] == (T0 + datetime.timedelta(minutes=61, seconds=30)).isoformat()
    _clock(monkeypatch, T0 + datetime.timedelta(minutes=62))
    out = await _feed(db, cursor)
    assert [m["seq"] for m in out["messages"]] == [3]                       # the next wake brings it, once
    again = await _feed(db, out["next_cursor"])
    assert again["messages"] == []


async def test_the_owners_line_passes_a_spent_budget_and_brings_the_held_lines(monkeypatch):
    db = _db({"budget_per_hour": 1})
    _line(db, 1, T0)
    _clock(monkeypatch, T0 + datetime.timedelta(seconds=10))
    first = await _feed(db)
    _line(db, 2, T0 + datetime.timedelta(minutes=1))
    _clock(monkeypatch, T0 + datetime.timedelta(minutes=1, seconds=10))
    held = await _feed(db, first["next_cursor"])
    assert held["messages"] == []
    _line(db, 3, T0 + datetime.timedelta(minutes=2), sender=("developer", str(OWNER_DEV)))
    _clock(monkeypatch, T0 + datetime.timedelta(minutes=2, seconds=10))
    out = await _feed(db, first["next_cursor"])
    assert [m["seq"] for m in out["messages"]] == [2, 3]


async def test_an_approval_card_passes_quiet_hours(monkeypatch):
    """On call: the line naming me is held by quiet hours; a decision about my approval passes and brings it."""
    db = _db({"quiet_hours": "11:00-13:00"}, mode="on-call")
    _line(db, 1, T0, mentions=[{"key": cs.principal_key("agent", ME), "token": "session-code"}])
    _clock(monkeypatch, T0 + datetime.timedelta(seconds=10))
    held = await _feed(db)
    assert held["messages"] == [] and held["held_until"] == (T0 + datetime.timedelta(hours=1)).isoformat()
    card = {"v": 1, "type": "approval.request", "data": {"approval_id": "apr_1", "title": "t", "requester_did": ME},
            "refs": {"approval_id": "apr_1"}}
    _line(db, 2, T0 + datetime.timedelta(minutes=1), sender=("agent", ME), card=card)
    _line(db, 3, T0 + datetime.timedelta(minutes=2), card={**card, "type": "approval.decided",
                                                           "data": {**card["data"], "decision": "approved"}})
    _clock(monkeypatch, T0 + datetime.timedelta(minutes=2, seconds=10))
    out = await _feed(db, held["next_cursor"])
    assert [m["seq"] for m in out["messages"]] == [1, 3]                   # its own request is never its own news


async def test_a_wake_in_one_room_brings_what_another_room_held(monkeypatch):
    db = _db({"quiet_hours": "11:00-13:00"}, other_rules=None)
    _line(db, 1, T0)
    _line(db, 1, T0 + datetime.timedelta(seconds=5), conv=OTHER_CONV)
    _clock(monkeypatch, T0 + datetime.timedelta(seconds=10))
    out = await _feed(db)
    assert sorted((m["conversation_id"], m["seq"]) for m in out["messages"]) == [(CONV, 1), (OTHER_CONV, 1)]
    assert _seat_log(db) == [] and len(_seat_log(db, OTHER_CONV)) == 0    # a seat with no rules keeps no log; the held seat's not counted


async def test_control_a_seat_without_rules_reads_as_before(monkeypatch):
    db = _db(None)
    _line(db, 1, T0)
    _clock(monkeypatch, T0 + datetime.timedelta(seconds=1))
    out = await _feed(db)
    assert [m["seq"] for m in out["messages"]] == [1] and "held_until" not in out


# ─────────────────────────────── the live hook ───────────────────────────────

def _recipient(rules, log=()):
    return {"ptype": "agent", "wake_mode": "listen", "key": cs.principal_key("agent", ME), "agent_did": ME,
            "room_owner_id": OWNER_DEV, "room_owner_key": None, "wake_rules": rules, "wake_log": list(log)}


def test_the_hook_holds_in_quiet_hours_and_on_a_spent_budget(monkeypatch):
    line = {"kind": "text", "body": "a line", "mentions": None, "sender_ptype": "agent", "sender_id": "x"}
    owner = {**line, "sender_ptype": "developer", "sender_id": str(OWNER_DEV)}
    _clock(monkeypatch, T0)
    assert cs.live_wakes(_recipient({"quiet_hours": "11:00-13:00"}), line, "org") is False
    assert cs.live_wakes(_recipient({"quiet_hours": "11:00-13:00"}), owner, "org") is True
    spent = [(T0 - datetime.timedelta(minutes=5)).timestamp()]
    assert cs.live_wakes(_recipient({"budget_per_hour": 1}, spent), line, "org") is False
    assert cs.live_wakes(_recipient({"budget_per_hour": 2}, spent), line, "org") is True
    assert cs.live_wakes(_recipient(None), line, "org") is True             # no rules: as before


# ─────────────────────────────── the setter ───────────────────────────────

async def test_a_member_sets_its_own_rules_and_the_answer_names_them(monkeypatch):
    db = _db(None)
    me = cs.Actor("agent", agent_did=ME, display_name="session-code")

    async def _resolve(db_, conv, actor, **kw):
        return db_.sync.query(models.ConversationParticipant).filter_by(conversation_id=conv.id, agent_did=ME).one()
    monkeypatch.setattr(cs, "resolve_membership", _resolve)
    # the mode stays (a mode change writes its line in the room, the wake mode tests' own); the rules alone change: no line
    answer, msg, _ = await cs.set_wake_mode(db, CONV, me, "listen", None, rules={"gather_seconds": 60, "budget_per_hour": 12})
    assert answer["wake_rules"] == {"gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": None}
    assert answer["changed"] is True and msg is None
    db.sync.expire_all()
    seat = db.sync.query(models.ConversationParticipant).filter_by(conversation_id=CONV, agent_did=ME).one()
    assert seat.wake_rules == {"gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": None} and seat.wake_mode == "listen"
    again, _, _ = await cs.set_wake_mode(db, CONV, me, "listen", None, rules={"gather_seconds": 60})
    assert again["changed"] is False                                     # the same rule again changes nothing
    cleared, _, _ = await cs.set_wake_mode(db, CONV, me, "listen", None, rules={"gather_seconds": None, "budget_per_hour": None})
    db.sync.expire_all()
    assert cleared["changed"] is True and db.sync.query(models.ConversationParticipant).filter_by(
        conversation_id=CONV, agent_did=ME).one().wake_rules is None          # every rule cleared: none, as before
    with pytest.raises(cs.ChatError) as e:
        await cs.set_wake_mode(db, CONV, me, "on-call", None, rules={"budget_per_hour": 500})
    assert e.value.status_code == 422 and "budget_per_hour" in e.value.detail


def test_the_route_takes_the_rules_beside_the_mode():
    from agentvault_registry.routers.chat import WakeModeSet
    body = WakeModeSet(mode="on-call", member="agt:x", gather_seconds=60, budget_per_hour=12, quiet_hours="22:00-07:00")
    assert body.rule_changes() == {"gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": "22:00-07:00"}
    assert WakeModeSet(mode="listen").rule_changes() == {}
    assert WakeModeSet.model_validate({"mode": "listen", "quiet_hours": None}).rule_changes() == {"quiet_hours": None}
