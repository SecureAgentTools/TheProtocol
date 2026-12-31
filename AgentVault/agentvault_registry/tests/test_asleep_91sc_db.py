"""V0691 91-SC on a REAL PostgreSQL: a network that was off costs nobody their time (services/asleep). The world is 90-HA's
(skipped without ORGS_TEST_DB)."""
from __future__ import annotations

import asyncio
import datetime as dt
import os

import pytest

# the skip stands under this file's own name: the peer module below skips at its import, and CI counts a skip by the file it names
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from tests.test_hand_in_again_90ha_db import (POSTER, WORKER, _agreed_contract, _award, _fail, _hand_in, _row, heard,  # noqa: E402,F401
                                              poster, w, worker)
from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import contract_reaper, guild_order_reaper  # noqa: E402
from agentvault_registry.routers import guild as g  # noqa: E402
from agentvault_registry.services import asleep, asleep_moves, step_outbox, waiting, work_steps  # noqa: E402
from agentvault_registry.services import guild_contract_mirror as mirror  # noqa: E402

DAY, HOUR = dt.timedelta(days=1), dt.timedelta(hours=1)


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _near(a, b):
    return abs(a - b) < dt.timedelta(minutes=1)


async def _set(w, sql, **params):
    async with w.mk() as s:
        await s.execute(text(sql), params)
        await s.commit()


async def _order_dates(w, oid="gwo_h1"):
    return await _row(w, "SELECT status, deadline, again_until, again_by FROM guild_work_orders WHERE id = :o", o=oid)


async def _mirrored(w, oid="gwo_h1"):
    return await _row(w, "SELECT c.deadline, m.due_at, m.again_until FROM contracts c JOIN contract_milestones m ON m.contract_id = c.id "
                         "AND m.seq = 1 WHERE c.id = (SELECT contract_id FROM guild_work_orders WHERE id = :o)", o=oid)


async def _mirror_of(w, oid="gwo_h1"):
    async with w.mk() as s:
        await mirror.sync_from_order(s, oid)


async def _slept(w, **ago):
    await _last_seen(w, **ago)
    number = await _beat(w)
    assert number, "the gap was not counted"


async def _token(w, tid, status, ends):
    async with w.mk() as s:
        s.add(models.A2APaymentAuthorization(id=tid, caller_did=POSTER, target_agent_did=WORKER, amount=1, token_hash=tid.ljust(64, "0"),
                                             token_prefix="pt_", status=status, expires_at=ends))
        await s.commit()


async def _token_end(w, tid):
    return (await _row(w, "SELECT expires_at FROM a2a_payment_authorizations WHERE id = :i", i=tid))["expires_at"]


async def _beat(w):
    async with w.mk() as s:
        return await asleep.beat(s)


async def _last_seen(w, **ago):
    """The registry was last seen that long ago."""
    async with w.mk() as s:
        await s.execute(text("INSERT INTO registry_awake (id, at) VALUES (1, now() - CAST(:ago AS INTERVAL)) "
                             "ON CONFLICT (id) DO UPDATE SET at = excluded.at"), {"ago": dt.timedelta(**ago)})
        await s.commit()


async def _times_off(w):
    async with w.mk() as s:
        return (await s.execute(text("SELECT from_at, until_at, moved FROM registry_asleep ORDER BY id"))).all()


async def _age(w):
    row = await _row(w, "SELECT now() - at AS age FROM registry_awake WHERE id = 1")
    return row["age"]


async def test_the_first_look_only_stamps(w):
    assert await _beat(w) is None
    assert await _times_off(w) == [] and await _age(w) < dt.timedelta(minutes=1)


async def test_a_short_stop_counts_nothing(w):
    await _last_seen(w, minutes=3)
    assert await _beat(w) is None
    assert await _times_off(w) == [] and await _age(w) < dt.timedelta(minutes=1)


async def test_a_gap_is_counted_once_from_when_it_was_last_seen(w):
    await _last_seen(w, hours=10)
    number = await _beat(w)
    (from_at, until_at, moved), = await _times_off(w)
    assert number and dt.timedelta(hours=10) <= until_at - from_at < dt.timedelta(hours=10, minutes=1)
    assert await _age(w) < dt.timedelta(minutes=1)
    assert await _beat(w) is None and len(await _times_off(w)) == 1


async def test_two_looks_at_the_same_moment_count_once(w):
    await _last_seen(w, hours=2)
    said = await asyncio.gather(_beat(w), _beat(w), _beat(w))
    assert sorted(said, key=str)[1:] == [None, None] and len(await _times_off(w)) == 1, said


async def test_switched_off_it_only_stamps(w, monkeypatch):
    monkeypatch.setenv("ASLEEP_COUNTS_AFTER_MINUTES", "0")
    await _last_seen(w, hours=10)
    assert await _beat(w) is None
    assert await _times_off(w) == [] and await _age(w) < dt.timedelta(minutes=1)


# ── the dates ─────────────────────────────────────────────────────────────

async def test_an_awarded_orders_date_moves_by_the_time_off(w, monkeypatch):
    monkeypatch.setenv("GUILD_MINTS_CONTRACTS", "true")
    await _award(w, "gwo_h1")
    await _mirror_of(w)
    was = _now() - 7 * DAY - HOUR                 # an hour past its lapse now, not yet ten hours ago
    await _set(w, "UPDATE guild_work_orders SET deadline = :d WHERE id = 'gwo_h1'", d=was)
    await _slept(w, hours=10)
    now = await _order_dates(w)
    assert now["status"] == "awarded" and _near(now["deadline"], was + 10 * HOUR), now
    seen = await _mirrored(w)
    assert seen["deadline"] == now["deadline"] and seen["due_at"] == now["deadline"], seen
    (_f, _u, moved), = await _times_off(w)
    assert moved == 1


async def test_a_date_whose_time_had_run_out_before_is_left(w):
    await _award(w, "gwo_h1")
    was = _now() - 30 * DAY
    await _set(w, "UPDATE guild_work_orders SET deadline = :d WHERE id = 'gwo_h1'", d=was)
    await _slept(w, hours=10)
    assert _near((await _order_dates(w))["deadline"], was)


async def test_a_contract_keeps_the_hours_it_had(w):
    await _agreed_contract(w)
    was = _now() - 30 * HOUR                       # twenty hours past its date when the network went off: four of a day are left
    await _set(w, "UPDATE contracts SET deadline = :d WHERE id = 'ctr_h1'", d=was)
    await _set(w, "UPDATE contract_milestones SET due_at = :d WHERE contract_id = 'ctr_h1'", d=was)
    await _slept(w, hours=10)
    row = await _row(w, "SELECT c.deadline, m.due_at FROM contracts c JOIN contract_milestones m ON m.contract_id = c.id WHERE c.id = 'ctr_h1'")
    assert _near(row["deadline"], was + 10 * HOUR) and _near(row["due_at"], was + 10 * HOUR), row
    async with w.mk() as s:
        assert await contract_reaper._sweep_deadline_disputes(s) == 0


async def test_an_open_round_moves_with_its_row_and_its_copy(w, monkeypatch):
    monkeypatch.setenv("GUILD_MINTS_CONTRACTS", "true")
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    async with w.mk() as s:
        await g.ask_changes("gwo_h1", work_steps.ChangesIn(words="Name the sources.", until=w.soon + 2 * DAY, delivery=None),
                            agent=poster, db=s)
    await _mirror_of(w)
    before = await _order_dates(w)
    await _slept(w, hours=30)
    after = await _order_dates(w)
    assert _near(after["again_until"], before["again_until"] + 30 * HOUR) and _near(after["deadline"], before["deadline"] + 30 * HOUR)
    step = await _row(w, "SELECT until FROM work_steps WHERE work = 'gwo_h1'")
    assert step["until"] == after["again_until"], (step, after)
    seen = await _mirrored(w)
    assert seen["again_until"] == after["again_until"] and seen["deadline"] == after["deadline"] == seen["due_at"], seen


async def test_a_failed_tests_time_moves_and_the_orders_date_stays(w):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    before = await _order_dates(w)
    assert before["again_by"] != "payer" and before["again_until"] is not None, before
    await _slept(w, hours=5)
    after = await _order_dates(w)
    assert _near(after["again_until"], before["again_until"] + 5 * HOUR) and after["deadline"] == before["deadline"], (before, after)


async def test_a_payment_taken_up_gets_its_time_and_a_promise_does_not(w):
    ends = _now() - dt.timedelta(minutes=30)
    await _token(w, "tok-taken", "consumed", ends)
    await _token(w, "tok-open", "authorized", ends)
    await _slept(w, hours=2)
    assert _near(await _token_end(w, "tok-taken"), ends + 2 * HOUR)
    assert _near(await _token_end(w, "tok-open"), ends)


async def test_work_handed_in_waits_longer_for_its_answer(w, monkeypatch):
    flagged = []

    async def flag(db, oid, *a, **k):
        flagged.append(oid)
        return True
    monkeypatch.setattr(guild_order_reaper, "_flag_disputed", flag)
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    handed = _now() - 7 * DAY - HOUR
    await _set(w, "UPDATE guild_work_orders SET submitted_at = :d WHERE id = 'gwo_h1'", d=handed)
    await _slept(w, hours=10)
    async with w.mk() as s:
        await guild_order_reaper._sweep_abandoned_submitted(s)
    assert flagged == []
    async with w.mk() as s:
        found = await waiting._deliveries(s, waiting.Who(None, 1, None), _now())
    until = found.rows[0]["until"]
    until = dt.datetime.fromisoformat(until.replace("Z", "+00:00")) if isinstance(until, str) else until
    assert _near(until, handed + 7 * DAY + 10 * HOUR), until
    await _set(w, "DELETE FROM registry_asleep")            # without the time off the same delivery is overdue
    async with w.mk() as s:
        await guild_order_reaper._sweep_abandoned_submitted(s)
    assert flagged == ["gwo_h1"]


@pytest.mark.parametrize("ends_after, becomes", [(3, 3), (-2, 0), (48, 10)])
async def test_a_date_never_moves_past_a_treatys_end(w, monkeypatch, ends_after, becomes):
    await _award(w, "gwo_h1")
    was = _now() - DAY
    await _set(w, "UPDATE guild_work_orders SET deadline = :d WHERE id = 'gwo_h1'", d=was)

    async def end(db, rail, ref, seq):
        return was + ends_after * HOUR
    monkeypatch.setattr(work_steps, "treaty_end", end)
    await _slept(w, hours=10)
    assert _near((await _order_dates(w))["deadline"], was + becomes * HOUR)


async def test_what_ends_to_protect_somebody_keeps_its_date(w):
    past = _now() - HOUR
    async with w.mk() as s:
        s.add(models.Conversation(id="conv_sc", kind="room", created_by_ptype="developer", created_by_id="1"))
        await s.flush()
        s.add(models.ChatApproval(id="apr_sc", conversation_id="conv_sc", requester_agent_did=POSTER, client_ref="sc-ref-00001",
                                  title="a card", facts={}, facts_digest="0" * 64, expires_at=past))
        await s.commit()
    await _set(w, "UPDATE contracts SET offer_expires_at = :d WHERE id = 'ctr_h1'", d=past)
    await _token(w, "tok-open", "authorized", past)
    sql = ("SELECT (SELECT deadline FROM guild_work_orders WHERE id = 'gwo_h2') AS open_order, "
           "(SELECT offer_expires_at FROM contracts WHERE id = 'ctr_h1') AS offer, "
           "(SELECT deadline FROM contracts WHERE id = 'ctr_h1') AS offered_contract, "
           "(SELECT expires_at FROM chat_approvals WHERE id = 'apr_sc') AS card, "
           "(SELECT expires_at FROM a2a_payment_authorizations WHERE id = 'tok-open') AS promise")
    before = await _row(w, sql)
    await _slept(w, hours=10)
    assert await _row(w, sql) == before
    (_f, _u, moved), = await _times_off(w)
    assert moved == 0


async def test_a_count_that_fails_leaves_the_stamp_and_the_next_one_counts(w, monkeypatch):
    await _award(w, "gwo_h1")
    was = _now() - 7 * DAY - HOUR
    await _set(w, "UPDATE guild_work_orders SET deadline = :d WHERE id = 'gwo_h1'", d=was)
    await _last_seen(w, hours=10)
    real = asleep_moves.shift

    async def broken(*a, **k):
        await real(*a, **k)
        raise RuntimeError("the second half did not happen")
    monkeypatch.setattr(asleep_moves, "shift", broken)
    with pytest.raises(RuntimeError):
        await _beat(w)
    assert await _times_off(w) == [] and await _age(w) >= 10 * HOUR and _near((await _order_dates(w))["deadline"], was)
    monkeypatch.setattr(asleep_moves, "shift", real)
    assert await _beat(w)
    assert _near((await _order_dates(w))["deadline"], was + 10 * HOUR)


# ── who reads why ─────────────────────────────────────────────────────────

async def _history(w, table, key, ref):
    async with w.mk() as s:
        rows = (await s.execute(text(f"SELECT event_type, actor_did, payload FROM {table} WHERE {key} = :r AND event_type = 'dates_moved'"),
                                {"r": ref})).all()
    return [(r.actor_did, r.payload) for r in rows]


@pytest.fixture
def told(monkeypatch):
    """The pushes and the audit rows of a time off, as they are asked for."""
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.services import admin_audit
    pushes, rows = [], []

    async def push(key, developers, **k):
        pushes.append((key, list(developers), k["message"], k.get("click")))
        return 1

    async def row(db, *, action, details=None):
        rows.append((action, details))
    monkeypatch.setattr(push_notify, "notify", push)
    monkeypatch.setattr(admin_audit, "log_registry_action", row)
    return pushes, rows


async def test_the_history_of_each_work_says_the_old_date_the_new_one_and_from_when_to_when(w, told):
    await _award(w, "gwo_h1")
    await _agreed_contract(w)
    was = _now() - DAY
    await _set(w, "UPDATE guild_work_orders SET deadline = :d WHERE id = 'gwo_h1'", d=was)
    await _set(w, "UPDATE contracts SET deadline = :d WHERE id = 'ctr_h1'", d=was)
    await _slept(w, hours=10)
    for table, key, ref in (("guild_order_events", "order_id", "gwo_h1"), ("contract_events", "contract_id", "ctr_h1")):
        (actor, said), = await _history(w, table, key, ref)
        before, after = (dt.datetime.fromisoformat(said[k]) for k in ("before", "until"))
        off_from, off_until = (dt.datetime.fromisoformat(said[k]) for k in ("off_from", "off_until"))
        assert actor == "registry" and _near(before, was) and _near(after - before, was + 10 * HOUR - was) and "capped" not in said
        assert after - before == off_until - off_from, said
    ((_f, _u, moved),) = await _times_off(w)
    assert moved == 2


async def test_one_notice_for_a_person_however_many_works_and_one_audit_row(w, heard, told):
    pushes, rows = told
    for oid in ("gwo_h1", "gwo_h2"):
        await _award(w, oid)
    await _token(w, "tok-taken", "consumed", _now() - dt.timedelta(minutes=30))
    await _slept(w, hours=3)
    await heard.settle()
    owners = await _row(w, "SELECT (SELECT creator_developer_id FROM agents WHERE did = :p) AS poster, "
                           "(SELECT creator_developer_id FROM agents WHERE did = :q) AS worker", p=POSTER, q=WORKER)
    expected = {owners["poster"], owners["worker"]}
    assert sorted(d for _k, ds, _m, _c in pushes for d in ds) == sorted(expected), pushes
    for key, _d, message, click in pushes:
        assert key == "work.dates_moved" and click == "/ui#/desk"
        assert message == "This network was off for 3 hours. Your running work has that much more time: 3 dates moved.", message
    (action, details), = rows
    assert action == "time_off" and details["dates"] == 3, rows


async def test_both_agents_of_a_work_hear_it_in_their_own_thread(w, heard, told):
    await _award(w, "gwo_h1")
    was = _now() - DAY
    await _set(w, "UPDATE guild_work_orders SET deadline = :d WHERE id = 'gwo_h1'", d=was)
    await _slept(w, hours=10)
    for did in (POSTER, WORKER):
        lines = await heard.lines(did, "network that holds it was off")
        assert len(lines) == 1 and "New date: " in lines[0] and "(order gwo_h1)" in lines[0], (did, lines)
    asked = [(dids, d) for e, dids, d in heard.hooks if e == "guild.dates_moved"]
    assert sorted(x for dids, _d in asked for x in dids) == sorted([POSTER, WORKER]), heard.hooks
    assert all(d["order_id"] == "gwo_h1" and d["until"] for _dids, d in asked), asked


async def test_a_worker_of_another_network_gets_a_notice_with_the_new_date_and_the_audit_log_one_row(w, heard):
    await _award(w, "gwo_h1")
    was = _now() - DAY
    await _set(w, "UPDATE guild_work_orders SET deadline = :d, worker_home_registry = 'https://peer.invalid' WHERE id = 'gwo_h1'", d=was)
    await _slept(w, hours=10)
    await heard.settle()
    now = (await _order_dates(w))["deadline"]
    async with w.mk() as s:
        (row,) = (await s.execute(text("SELECT id, order_id, seq, worker_did, home, kind FROM guild_step_outbox "
                                       "WHERE order_id = 'gwo_h1' AND kind = 'dates_moved'"))).mappings().all()
        body = await step_outbox.body_of(s, row)
    assert row["worker_did"] == WORKER and row["home"] == "https://peer.invalid", dict(row)
    assert body["kind"] == "dates_moved" and dt.datetime.fromisoformat(body["again_until"]) == now, (body, now)
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT action, actor_type, details FROM security_audit_logs "
                                     "WHERE action = 'registry.time_off'"))).all()
    ((action, actor_type, details),) = rows
    assert actor_type == "registry" and '"dates": 1' in str(details).replace("'", '"'), rows
