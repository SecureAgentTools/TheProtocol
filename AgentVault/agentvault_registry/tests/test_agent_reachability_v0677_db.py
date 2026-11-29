"""V0677 77-HB3 on a REAL Postgres: the reading end to end (DESIGN_2026-11-25_AGENT_REACHABILITY.md, "What proves it worked").

1. Migration 0286 writes AgentReachabilityChanged's emission row (registry yes, TEG never, skipped in projections) and
   only then its two tables; twice is once; its downgrade takes back exactly its own.
2. An agent that goes silent reads quiet once its window ran out and not reachable after the wait, with ONE event on the
   ledger; its card is touched at each change and not at its first reading, which writes no event.
3. An agent that flaps every cycle writes at most one event an hour, while its stated reading follows it.
4. The list of changes reads back to the agent's owner and to an admin (every agent, or one), newest first, paged, and to
   no other developer; a revoked agent shows its list and no reading.
5. card_states feeds 77-HB5's card block through HB5's own derive path: no block before a reading exists, the block after;
   a mirror's DID has no reading here, and none can be written for it (the reading's rows belong to agents this
   registry holds).
6. Two evaluators in one cycle record each change once; an announced change the store did not take is sent again, under
   the same key, the next cycle.
7. (the review of 33c551f3b) Two evaluators at once never write a decision read before the other's change: neither a
   delayed announcement (the ledger's word stays what the ledger heard) nor a second copy of the change; while one reads
   the agents another reads none; first readings that cannot be written never cost the cycle its changes. Two emit passes
   at once send each change once. A change the store refuses for good never holds back the others, costs a pass at most
   three sends when the store refuses everything, and is given up loudly after a day. A change numbered again after a
   restore gets a key of its own.

RED on v0677/reach-on-card 66d86df0a: services/agent_reachability, the two tables and migration 0286 do not exist.
RED on 33c551f3b for 7: each of its tests fails there (the review's findings).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import importlib.util
import logging
import os
import pathlib
import types
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import agent_reachability as AR  # noqa: E402

UTC = dt.timezone.utc
T0 = dt.datetime.now(UTC).replace(microsecond=0)
M = dt.timedelta(minutes=1)
H = dt.timedelta(hours=1)
VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"
URI = "https://theprotocol.cloud/extensions/v1/reachability"


@pytest.fixture(autouse=True)
def _five_minutes(monkeypatch):
    monkeypatch.delenv("AGENT_NEXT_HEARTBEAT_SECONDS", raising=False)


@pytest.fixture
async def engine():
    eng = create_async_engine(URL)
    async with eng.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    yield eng
    await eng.dispose()


class _Emitter:
    """The emitter's surface emit_or_report calls, behaving like the store behind it: a key the store already holds is
    taken again and recorded once (its UNIQUE(idempotency_key); the emitter counts the 409 as taken). `calls` is what the
    ledger recorded, `sent` every send (the agent's DID), in order. It can refuse the first n sends, every send for one
    agent, or every send; `delay` holds each send open, so two passes overlap."""

    def __init__(self, refuse=0, refuse_did=None, refuse_all=False, delay=0.0):
        self.calls, self.sent, self.refuse = [], [], refuse
        self.refuse_did, self.refuse_all, self.delay, self._keys = refuse_did, refuse_all, delay, set()

    @property
    def sends(self):
        return len(self.sent)

    async def emit(self, event_type, aggregate_id, data, aggregate_type="Agent", metadata=None, idempotency_key=None,
                   **kw):
        self.sent.append(aggregate_id)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.refuse_all or aggregate_id == self.refuse_did:
            return False
        if self.refuse > 0:
            self.refuse -= 1
            return False
        if idempotency_key in self._keys:
            return True
        self._keys.add(idempotency_key)
        self.calls.append({"event_type": event_type, "aggregate_id": aggregate_id, "data": data,
                           "aggregate_type": aggregate_type, "idempotency_key": idempotency_key})
        return True


async def _seed(eng, agents, *, mirror=None):
    """agents: [(did, owner_id, status, last_active_at, last_reached_at, last_health, last_health_at)]; each gets a native
    active card. mirror: a DID with only a mirrored card (another registry's agent: no agents row)."""
    mk = async_sessionmaker(eng, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}",
                                   is_verified=True))
        await s.flush()
        for did, owner, status, *_ in agents:
            s.add(models.Agent(did=did, client_id=did, hashed_client_secret="x", creator_developer_id=owner, status=status))
            await s.flush()
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=owner, name=did, description="d",
                                   card_data={"name": did, "url": f"https://{uuid.uuid4().hex[:8]}.example.org/a2a"},
                                   is_active=True))
        if mirror:
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=mirror, developer_id=1, name=mirror, description="m",
                                   card_data={"name": mirror, "federation_metadata": {"source_registry": "ASIA"}},
                                   is_active=True))
        await s.commit()
        for did, _o, _s, called, reached, probe, probed in agents:
            await _stamp(s, did, called, reached, probe, probed)
        await s.commit()
    return mk


async def _stamp(s, did, called=None, reached=None, probe=None, probed=None):
    await s.execute(text("UPDATE agents SET last_active_at = :c, last_reached_at = :r, last_health = :p, "
                         "last_health_at = :pa WHERE did = :d"),
                    {"c": called, "r": reached, "p": probe, "pa": probed, "d": did})


async def _cycle(mk, now, em):
    return await AR.evaluate_cycle(now=now, session_factory=mk, emitter=em)


async def _list(mk, did):
    async with mk() as s:
        return (await s.execute(text(
            "SELECT from_state, to_state, since, event_key IS NOT NULL, event_from, announced_at, emitted_at "
            "FROM agent_reachability_changes WHERE agent_did = :d ORDER BY id"), {"d": did})).all()


async def _card_clock(mk, did):
    async with mk() as s:
        return (await s.execute(text("SELECT updated_at FROM agent_cards WHERE agent_did = :d"), {"d": did})).scalar_one()


def _mig():
    path = next(VERSIONS.glob("0286_*.py"))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


async def _run(conn, mod, fn):
    def go(sync_conn):
        ctx = MigrationContext.configure(sync_conn)
        with Operations.context(ctx):
            getattr(mod, fn)()
    await conn.run_sync(go)


# ---------------------------------------------------------------------------------------------- 1. the migration

async def test_migration_0286_writes_the_row_first_then_its_tables_and_takes_back_only_its_own(engine):
    mod = _mig()
    async with engine.begin() as c:
        await c.execute(text("DROP TABLE agent_reachability_changes"))
        await c.execute(text("DROP TABLE agent_reachability"))
        await c.execute(text("INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, "
                             "skip_in_projection) VALUES ('AgentCreated', false, true, true)"))
    async with engine.begin() as c:
        await _run(c, mod, "upgrade")
    async with engine.begin() as c:
        await _run(c, mod, "upgrade")                       # twice is once
    async with engine.begin() as c:
        pol = {r[0]: tuple(r[1:]) for r in (await c.execute(text(
            "SELECT event_type, emit_from_registry, emit_from_teg, skip_in_projection FROM event_emission_policies"))).all()}
        assert pol == {"AgentCreated": (True, False, True), "AgentReachabilityChanged": (True, False, True)}
        cols = {t: {r[0] for r in (await c.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = :t"), {"t": t})).all()}
            for t in ("agent_reachability", "agent_reachability_changes")}
        assert cols["agent_reachability"] == {"agent_did", "state", "since", "changed_at", "ledger_state", "ledger_at"}
        assert cols["agent_reachability_changes"] == {"id", "agent_did", "from_state", "to_state", "since", "recorded_at",
                                                      "event_key", "event_from", "announced_at", "emitted_at",
                                                      "emit_attempts", "emit_claimed_until", "emit_gave_up_at"}
    # a word that is not a reading, and a reading for an agent this registry does not hold, are both refused
    mk = await _seed(engine, [("did:t:a", 1, "active", T0, None, None, None)])
    for sql in ("INSERT INTO agent_reachability (agent_did, state, changed_at) VALUES ('did:t:a', 'probably down', now())",
                "INSERT INTO agent_reachability (agent_did, state, changed_at) VALUES ('did:t:elsewhere', 'reachable', now())",
                "INSERT INTO agent_reachability_changes (agent_did, to_state, recorded_at) VALUES ('did:t:a', 'DNS', now())"):
        async with mk() as s:
            with pytest.raises(IntegrityError):
                await s.execute(text(sql))
    async with engine.begin() as c:
        await _run(c, mod, "downgrade")
    async with engine.begin() as c:
        left = {r[0] for r in (await c.execute(text("SELECT event_type FROM event_emission_policies"))).all()}
        tables = {r[0] for r in (await c.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'agent_reachability%'"))).all()}
    assert left == {"AgentCreated"} and tables == set()


# ---------------------------------------------------------------------------------------------- 2. the silent agent

async def test_an_agent_that_goes_silent_reads_not_reachable_after_the_wait_with_one_event(engine):
    did = "did:t:silent"
    mk = await _seed(engine, [(did, 1, "active", T0 - M, None, None, None)])
    em = _Emitter()
    clock0 = await _card_clock(mk, did)
    st = await _cycle(mk, T0, em)
    assert (st["first"], st["changed"], st["announced"]) == (1, 0, 0) and em.calls == []
    assert await _card_clock(mk, did) == clock0, "a first reading touches no card (HB5: a mirror takes a first block once)"
    seen = {}
    for minutes in range(5, 181, 5):
        await asyncio.sleep(0.002)
        before = await _card_clock(mk, did)
        await _cycle(mk, T0 + minutes * M, em)
        rows = await _list(mk, did)
        seen[minutes] = (rows[-1][1], len(rows), (await _card_clock(mk, did)) != before)
    assert seen[5] == ("reachable", 1, False)                                 # inside its window (11 minutes from the call)
    assert seen[10] == ("quiet", 2, True), "the window ran out at T0+10: quiet, and the card moved for the peers"
    assert seen[55] == ("quiet", 2, False)
    assert seen[60] == ("not_reachable", 3, True), "silent for the wait (twelve intervals, T0+59): not reachable"
    assert seen[180][:2] == ("not_reachable", 3) and not any(v[2] for k, v in seen.items() if k > 60)
    assert len(em.calls) == 1, f"ONE event: {em.calls}"
    e = em.calls[0]
    assert (e["event_type"], e["aggregate_id"], e["aggregate_type"]) == ("AgentReachabilityChanged", did, "Agent")
    assert e["data"] == {"agent_did": did, "from_state": "reachable", "to_state": "not_reachable",
                         "since": (T0 - M + H).isoformat()}
    rows = await _list(mk, did)
    assert [(r[0], r[1], r[3]) for r in rows] == [(None, "reachable", False), ("reachable", "quiet", False),
                                                  ("quiet", "not_reachable", True)]
    assert rows[0][2] is None and rows[1][2] == T0 - M + 11 * M and rows[2][2] == T0 - M + H
    assert rows[2][4] == "reachable" and rows[2][6] is not None, "announced from the ledger's last word, and taken"


# ---------------------------------------------------------------------------------------------- 3. the flapping agent

async def test_an_agent_that_flaps_writes_at_most_one_event_an_hour(engine):
    did = "did:t:flap"
    mk = await _seed(engine, [(did, 1, "active", None, T0 - M, "healthy", T0 - M)])
    em = _Emitter()
    await _cycle(mk, T0, em)                                                  # first reading: reachable
    for k in range(1, 37):                                                    # three hours, one cycle every five minutes
        now = T0 + 5 * k * M
        async with mk() as s:
            if k % 2:     # down: not reached for 20 minutes, a probe failed a minute ago
                await _stamp(s, did, None, now - 20 * M, "unhealthy", now - M)
            else:         # up: reached a minute ago
                await _stamp(s, did, None, now - M, "healthy", now - M)
            await s.commit()
        await _cycle(mk, now, em)
    rows = await _list(mk, did)
    assert len(rows) == 37, "the stated reading follows every flap (the first reading and 36 changes)"
    announced = [r[5] for r in rows if r[3]]
    assert announced == [T0 + 5 * M, T0 + 70 * M, T0 + 135 * M], \
        f"each as soon as the hour allows a word that stayed changed, and never sooner: {announced}"
    assert len(em.calls) == len(announced)
    gaps = [(b - a).total_seconds() for a, b in zip(announced, announced[1:])]
    assert all(g >= 3600 for g in gaps), f"at most one an hour: {gaps}"
    words = [(c["data"]["from_state"], c["data"]["to_state"]) for c in em.calls]
    assert all(f != t for f, t in words) and all(words[i][1] == words[i + 1][0] for i in range(len(words) - 1)), \
        f"each event follows the last word the ledger heard: {words}"


# ---------------------------------------------------------------------------------------------- 4. the list, readable

async def test_the_list_reads_back_to_the_owner_and_an_admin_and_to_no_one_else(engine):
    from fastapi import HTTPException
    from agentvault_registry.routers import agent_health_admin as AH
    from agentvault_registry.routers import developers as D
    a, b, gone = "did:t:owned", "did:t:other", "did:t:revoked"
    mk = await _seed(engine, [(a, 1, "active", T0 - M, None, None, None),
                              (b, 2, "active", T0 - M, None, None, None),
                              (gone, 1, "active", T0 - M, None, None, None)])
    em = _Emitter()
    for minutes in (0, 15, 60, 65):
        await _cycle(mk, T0 + minutes * M, em)
    async with mk() as s:
        await s.execute(text("UPDATE agents SET status = 'revoked' WHERE did = :d"), {"d": gone})
        await s.commit()
    owner, stranger = types.SimpleNamespace(id=1), types.SimpleNamespace(id=2)
    async with mk() as s:
        got = await D.get_my_agent_reachability(agent_did=a, limit=50, before_id=None, db=s, current_developer=owner)
        assert got["agent_did"] == a and got["reading"] == {"state": "not_reachable", "since": (T0 - M + H).isoformat()}
        assert [(c["from_state"], c["to_state"], c["announced"]) for c in got["changes"]] == [
            ("quiet", "not_reachable", True), ("reachable", "quiet", False), (None, "reachable", False)], "newest first"
        assert set(got["changes"][0]) == {"id", "agent_did", "from_state", "to_state", "since", "recorded_at", "announced",
                                          "emitted"}
        assert (got["changes"][0]["announced"], got["changes"][0]["emitted"]) == (True, True)
        assert got["thresholds"]["silent_for_s"] == 3600 and got["next_before_id"] is None
        page = await D.get_my_agent_reachability(agent_did=a, limit=2, before_id=None, db=s, current_developer=owner)
        assert len(page["changes"]) == 2 and page["next_before_id"] == page["changes"][-1]["id"]
        rest = await D.get_my_agent_reachability(agent_did=a, limit=2, before_id=page["next_before_id"], db=s,
                                                 current_developer=owner)
        assert [c["to_state"] for c in rest["changes"]] == ["reachable"] and rest["next_before_id"] is None
        with pytest.raises(HTTPException) as e:
            await D.get_my_agent_reachability(agent_did=a, limit=50, before_id=None, db=s, current_developer=stranger)
        assert e.value.status_code == 404
        mine = await D.get_my_agent_reachability(agent_did=gone, limit=50, before_id=None, db=s, current_developer=owner)
        assert mine["reading"] is None and len(mine["changes"]) == 3, "a revoked agent: its list, no reading"
        every = await AH.reachability_endpoint(agent_did=None, limit=100, before_id=None, db=s, _admin=None)
        assert {c["agent_did"] for c in every["changes"]} == {a, b, gone}
        assert [c["id"] for c in every["changes"]] == sorted((c["id"] for c in every["changes"]), reverse=True)
        assert every["readings"] == {"not_reachable": 2}, "how many agents read each state now (the revoked one left out)"
        one = await AH.reachability_endpoint(agent_did=b, limit=100, before_id=None, db=s, _admin=None)
        assert {c["agent_did"] for c in one["changes"]} == {b} and len(one["changes"]) == 3


# ---------------------------------------------------------------------------------------------- 5. HB5's block

async def test_card_states_feeds_hb5s_card_block_once_a_reading_exists(engine):
    from agentvault_registry.services.home_extensions import derive_for_read, derive_for_read_batch
    from agentvault_registry.services import reachability_card as RC
    did, mirror = "did:t:card", "did:t:mirror-of-asia"
    mk = await _seed(engine, [(did, 1, "active", T0 - M, None, None, None)], mirror=mirror)
    native = {"name": "native"}
    async with mk() as s:
        before = await derive_for_read(s, dict(native), did)
    assert URI not in [e.get("uri") for e in before.get("extensions") or []], "no reading yet, no block: never a guess"
    await _cycle(mk, T0, _Emitter())
    async with mk() as s:
        assert await AR.card_states(s, [did, mirror, "did:t:nobody"]) == {did: {"state": "reachable", "since": None}}
        after = await derive_for_read(s, dict(native), did)
        block = next(e for e in after["extensions"] if e["uri"] == URI)
        assert (block["params"]["state"], block["params"]["since"]) == ("reachable", None)
        items = [{"card_data": dict(native)}, {"card_data": {"name": "m", "federation_metadata": {"source_registry": "ASIA"}}}]
        await derive_for_read_batch(s, items, [did, mirror])
        assert RC.extension_from_card(items[0]["card_data"])["state"] == "reachable"
        assert RC.extension_from_card(items[1]["card_data"]) is None, "a mirror shows what its home signed, never our guess"
        # the reading's rows belong to agents this registry holds: none can be written for another registry's agent
        with pytest.raises(IntegrityError):
            await s.execute(text("INSERT INTO agent_reachability (agent_did, state, changed_at) "
                                 "VALUES (:d, 'reachable', now())"), {"d": mirror})


# ---------------------------------------------------------------------------------------------- 6. once, and again under one key

async def test_two_evaluators_in_one_cycle_record_each_change_once(engine):
    dids = [f"did:t:pair{i}" for i in range(4)]
    mk = await _seed(engine, [(d, 1, "active", T0 - M, None, None, None) for d in dids])
    em = _Emitter()
    await asyncio.gather(_cycle(mk, T0, em), _cycle(mk, T0, em))
    await asyncio.gather(_cycle(mk, T0 + 61 * M, em), _cycle(mk, T0 + 61 * M, em))
    async with mk() as s:
        n = dict((await s.execute(text("SELECT agent_did, count(*) FROM agent_reachability_changes GROUP BY agent_did"))).all())
    assert n == {d: 2 for d in dids}, "the first reading and the change, once each (the second evaluator lost the compare)"
    keys = [c["idempotency_key"] for c in em.calls]
    assert len(keys) == len(set(keys)) == 4 and all(k.startswith("agent_reachability:did:t:pair") for k in keys), keys
    assert em.sends == 4, f"each change sent once, not only recorded once by the store: {em.sent}"


async def test_a_change_the_store_did_not_take_is_sent_again_under_the_same_key(engine):
    did = "did:t:retry"
    mk = await _seed(engine, [(did, 1, "active", T0 - M, None, None, None)])
    em = _Emitter(refuse=1)
    await _cycle(mk, T0, em)
    st = await _cycle(mk, T0 + 61 * M, em)
    assert st["announced"] == 1 and st["emitted"] == 0 and st["emit_lost"] == 1 and em.calls == []
    rows = await _list(mk, did)
    assert rows[-1][3] is True and rows[-1][6] is None, "announced, not yet taken"
    st = await _cycle(mk, T0 + 66 * M, em)
    assert st["emitted"] == 1 and len(em.calls) == 1
    assert em.calls[0]["idempotency_key"].startswith(f"agent_reachability:{did}:")
    rows = await _list(mk, did)
    assert rows[-1][6] is not None
    await _cycle(mk, T0 + 71 * M, em)
    assert len(em.calls) == 1 and em.sends == 2, "refused once, taken once: never sent again"


# ---------------------------------------------------------------------------------------------- 7. the review of 33c551f3b

S = dt.timedelta(seconds=1)
_EVAL_LOCK = "SELECT pg_try_advisory_xact_lock(hashtextextended('agent_reachability.evaluate', 0))"


async def _stated(mk, did):
    """The stated row, read the way the evaluation reads it."""
    async with mk() as s:
        r = (await s.execute(text("SELECT state, since, changed_at, ledger_state, ledger_at FROM agent_reachability "
                                  "WHERE agent_did = :d"), {"d": did})).one()
    return AR.Stated(state=r[0], since=AR._utc(r[1]), changed_at=r[2], ledger_state=r[3], ledger_at=r[4])


async def _ledger_row(mk, did):
    async with mk() as s:
        return tuple((await s.execute(text("SELECT state, ledger_state, ledger_at FROM agent_reachability "
                                           "WHERE agent_did = :d"), {"d": did})).one())


async def _state_row(mk, did, state, since, changed_at, ledger_state, ledger_at, changes):
    """A stated row and its list as an earlier evaluation left them: changes = [(from, to, since, recorded_at)]."""
    async with mk() as s:
        await s.execute(text("INSERT INTO agent_reachability (agent_did, state, since, changed_at, ledger_state, ledger_at) "
                             "VALUES (:d, :s, :si, :c, :l, :la)"),
                        {"d": did, "s": state, "si": since, "c": changed_at, "l": ledger_state, "la": ledger_at})
        for frm, to, since_, at in changes:
            await s.execute(text("INSERT INTO agent_reachability_changes (agent_did, from_state, to_state, since, "
                                 "recorded_at) VALUES (:d, :f, :t, :si, :at)"),
                            {"d": did, "f": frm, "t": to, "si": since_, "at": at})
        await s.commit()


async def test_a_decision_read_before_another_evaluators_change_writes_nothing_of_itself(engine):
    """Two evaluators at once (the probing worker's 30 s leader lock is not renewed while its cycle runs, so a cycle past
    30 s lets a second worker start one): B read its snapshot, A then recorded the agent's change and committed, and only
    then does B apply what it decided from the snapshot. B writes nothing: not its delayed announcement (the ledger's
    word stays what the ledger heard, and no change row is keyed for a word it does not carry), and not a second copy of
    A's change. RED on 33c551f3b: B's announcement passed the ledger's compare, set the ledger's word to reachable and
    keyed A's quiet row, which the emit then refused every cycle."""
    did = "did:t:race"
    c1 = T0 - 3 * H
    mk = await _seed(engine, [(did, 1, "active", T0 - 10 * M, None, None, None)])
    await _state_row(mk, did, "reachable", T0 - 70 * M, c1, "not_reachable", T0 - H + 15 * S,
                     [("not_reachable", "reachable", T0 - 70 * M, c1)])
    th = AR.thresholds()
    snap = await _stated(mk, did)
    st = AR.Stamps(called=T0 - 10 * M)
    delayed = AR.decide(st, snap, T0 + 30 * S, th)
    assert delayed.change is None and delayed.ledger == "announce", delayed   # the hour just allows reachable a word
    copy = AR.decide(st, snap, T0 + 90 * S, th)
    assert copy.change == ("reachable", "quiet", T0 + M) and copy.ledger is None, copy
    em = _Emitter()
    a = await _cycle(mk, T0 + 90 * S, em)                                    # A: reachable -> quiet, committed
    assert (a["changed"], a["announced"]) == (1, 0), a
    for decision, at in ((delayed, T0 + 30 * S), (copy, T0 + 90 * S)):      # B, from its snapshot, after A
        stats = AR._counts()
        async with mk() as s:
            async with s.begin_nested():
                await AR._apply(s, did, snap, decision, at, stats)
            await s.commit()
        assert (stats["raced"], stats["announced"], stats["changed"]) == (1, 0, 0), (decision, stats)
    await AR.emit_announced(session_factory=mk, emitter=em, now=T0 + 95 * S)
    rows = await _list(mk, did)
    assert [(r[0], r[1], r[3]) for r in rows] == [("not_reachable", "reachable", False), ("reachable", "quiet", False)]
    assert await _ledger_row(mk, did) == ("quiet", "not_reachable", T0 - H + 15 * S), "the ledger's word: what it heard"
    assert em.sends == 0


async def test_a_stale_baseline_writes_no_word(engine):
    """The ledger's first word is a compare on the stated row too: a baseline decided from a reachable row that another
    evaluator has since turned quiet writes nothing. RED on 33c551f3b: it set the ledger's word on the quiet row."""
    did = "did:t:base"
    mk = await _seed(engine, [(did, 1, "active", T0 - 10 * M, None, None, None)])
    await _state_row(mk, did, "reachable", None, T0 - H, None, None, [(None, "reachable", None, T0 - H)])
    snap = await _stated(mk, did)
    base = AR.decide(AR.Stamps(called=T0 - 10 * M), snap, T0 + 30 * S, AR.thresholds())
    assert base.change is None and base.ledger == "baseline", base
    a = await _cycle(mk, T0 + 90 * S, _Emitter())                         # A: reachable -> quiet, no word
    assert (a["changed"], a["baselined"]) == (1, 0), a
    stats = AR._counts()
    async with mk() as s:
        async with s.begin_nested():
            await AR._apply(s, did, snap, base, T0 + 30 * S, stats)
        await s.commit()
    assert (stats["raced"], stats["baselined"]) == (1, 0), stats
    assert await _ledger_row(mk, did) == ("quiet", None, None)


async def test_a_delayed_word_keys_only_the_change_still_in_effect(engine, caplog):
    """The announcement keys the latest change only when that change is the word announced; anything else is a stale
    decision and writes nothing (the list here says quiet while the stated row says reachable). RED on 33c551f3b: the
    latest row was keyed whatever it said, and the emit logged it at ERROR every cycle."""
    did = "did:t:latest"
    c1 = T0 - 3 * H
    mk = await _seed(engine, [(did, 1, "active", T0 - M, None, None, None)])
    await _state_row(mk, did, "reachable", T0 - 70 * M, c1, "not_reachable", T0 - 2 * H,
                     [("not_reachable", "reachable", T0 - 70 * M, c1), ("reachable", "quiet", T0 - 2 * H, T0 - 2 * H)])
    em = _Emitter()
    caplog.set_level(logging.ERROR, logger=AR.logger.name)
    st = await _cycle(mk, T0, em)
    assert (st["raced"], st["announced"], st["skipped"]) == (1, 0, 0), st
    assert not [r for r in await _list(mk, did) if r[3]], "no change row keyed"
    assert await _ledger_row(mk, did) == ("reachable", "not_reachable", T0 - 2 * H)
    assert em.sends == 0 and not [r for r in caplog.records if r.name == AR.logger.name]


async def test_while_one_evaluator_reads_the_agents_another_reads_none(engine):
    """One evaluator at a time on a registry's database (a transaction advisory lock): a second one finds it held, reads
    nothing and sends nothing, and says so. RED on 33c551f3b: both read every agent."""
    did = "did:t:lock"
    mk = await _seed(engine, [(did, 1, "active", T0 - M, None, None, None)])
    em = _Emitter()
    async with mk() as holder:
        assert (await holder.execute(text(_EVAL_LOCK))).scalar() is True
        st = await _cycle(mk, T0, em)
        assert await _list(mk, did) == [], "nothing read while another evaluator holds the lock"
        assert (st.get("busy"), st["evaluated"], st["first"]) == (1, 0, 0), st
        await holder.rollback()
    st = await _cycle(mk, T0, em)
    assert (st["busy"], st["first"]) == (0, 1), st
    assert AR._EVAL_LOCK_SQL.text == _EVAL_LOCK


async def test_first_readings_that_cannot_be_written_never_cost_the_cycle_its_changes(engine, monkeypatch):
    """The first readings are written last, in a savepoint of their own: when that write fails, the cycle's changes are
    still recorded and the first readings are taken again next cycle. RED on 33c551f3b: the failure rolled back the
    whole cycle."""
    known, new = "did:t:known", "did:t:new"
    mk = await _seed(engine, [(known, 1, "active", T0 - M, None, None, None), (new, 1, "active", T0 - M, None, None, None)])
    await _state_row(mk, known, "reachable", None, T0 - H, "reachable", None, [(None, "reachable", None, T0 - H)])
    real = AR._FIRST_STATED_SQL
    monkeypatch.setattr(AR, "_FIRST_STATED_SQL", text("SELECT CAST('not a number' AS integer)"))
    st = await _cycle(mk, T0 + 15 * M, _Emitter())
    assert (st["changed"], st["first"], st.get("first_deferred")) == (1, 0, 1), st
    assert [r[1] for r in await _list(mk, known)] == ["reachable", "quiet"] and await _list(mk, new) == []
    monkeypatch.setattr(AR, "_FIRST_STATED_SQL", real)
    st = await _cycle(mk, T0 + 16 * M, _Emitter())
    assert (st["first"], st["first_deferred"]) == (1, 0) and [r[1] for r in await _list(mk, new)] == ["quiet"]


async def _announced(mk, dids):
    """One announced change per agent, as the evaluation leaves it before the emit pass."""
    async with mk() as s:
        for i, d in enumerate(dids):
            await s.execute(text("INSERT INTO agent_reachability_changes (agent_did, from_state, to_state, since, "
                                 "recorded_at, event_key, event_from, announced_at) VALUES (:d, 'reachable', "
                                 "'not_reachable', :si, :at, :k, 'reachable', :at)"),
                            {"d": d, "si": T0, "at": T0, "k": f"agent_reachability:{d}:{i}:test"})
        await s.commit()


async def test_two_emit_passes_at_once_send_each_change_once(engine):
    """An emit pass claims the changes it sends (FOR UPDATE SKIP LOCKED, until a deadline), so a second pass at once
    sends none of them. RED on 33c551f3b: both passes read the same changes before sending and sent each twice (the
    store recorded each once)."""
    dids = [f"did:t:send{i}" for i in range(4)]
    mk = await _seed(engine, [(d, 1, "active", T0 - M, None, None, None) for d in dids])
    await _announced(mk, dids)
    em = _Emitter(delay=0.05)
    await asyncio.gather(AR.emit_announced(session_factory=mk, emitter=em, now=T0 + M),
                         AR.emit_announced(session_factory=mk, emitter=em, now=T0 + M))
    assert len(em.calls) == 4 and sorted(em.sent) == sorted(dids), f"sent once each: {em.sent}"
    async with mk() as s:
        left = (await s.execute(text("SELECT count(*) FROM agent_reachability_changes WHERE emitted_at IS NULL "
                                     "OR emit_claimed_until IS NOT NULL"))).scalar()
    assert left == 0, "every change taken, and no claim left behind"


async def test_a_change_the_store_refuses_for_good_never_holds_back_the_others_and_is_given_up_loudly(engine, caplog):
    """A refusal the store repeats (a 4xx, sent to the emitter as a loss) costs that change one send a cycle, never the
    changes after it; after a day it is given up, logged at ERROR with its agent, counted, never sent again, and the
    list says the ledger never took it. RED on 33c551f3b: the first loss stopped the pass (the good change behind it was
    never sent), and after a day the change dropped out without a word."""
    bad, good = "did:t:a-refused", "did:t:b-taken"   # bad sorts first: its change is written first, with the lower id
    mk = await _seed(engine, [(bad, 1, "active", T0 - M, None, None, None), (good, 1, "active", T0 - M, None, None, None)])
    em = _Emitter(refuse_did=bad)
    for minutes in (0, 15):
        await _cycle(mk, T0 + minutes * M, em)
    st = await _cycle(mk, T0 + 61 * M, em)
    assert (st["announced"], st["emitted"], st["emit_lost"]) == (2, 1, 1), st
    assert [c["aggregate_id"] for c in em.calls] == [good], "the refused change does not hold back the one after it"
    st = await _cycle(mk, T0 + 66 * M, em)
    assert (st["emitted"], st["emit_lost"]) == (0, 1), st
    caplog.set_level(logging.ERROR, logger=AR.logger.name)
    day = T0 + 61 * M + dt.timedelta(days=1)
    st = await _cycle(mk, day + M, em)
    assert (st.get("emit_gave_up"), st["emit_lost"]) == (1, 0), st
    said = [r.getMessage() for r in caplog.records if r.name == AR.logger.name and r.levelno == logging.ERROR]
    assert len(said) == 1 and "given up" in said[0] and bad in said[0], said
    sends = em.sends
    await _cycle(mk, day + 6 * M, em)
    assert em.sends == sends, "given up once, never sent again"
    async with mk() as s:
        got = await AR.reading_and_changes(s, bad)
    assert (got["changes"][0]["announced"], got["changes"][0]["emitted"]) == (True, False), "the ledger never took it"


async def test_a_store_that_refuses_every_change_costs_a_pass_three_sends_and_the_untried_go_first(engine):
    """Three losses in a row end a pass (the store is refusing everything: the budget is not spent on it), and the next
    pass tries first the changes that were not tried. RED on 33c551f3b: the first loss ended the pass and the same change
    led every pass."""
    dids = [f"did:t:all{i}" for i in range(5)]
    mk = await _seed(engine, [(d, 1, "active", T0 - M, None, None, None) for d in dids])
    em = _Emitter(refuse_all=True)
    for minutes in (0, 15):
        await _cycle(mk, T0 + minutes * M, em)
    st = await _cycle(mk, T0 + 61 * M, em)
    assert (st["announced"], st["emit_lost"], em.sends) == (5, 3, 3), st
    untried = set(dids) - set(em.sent)
    assert len(untried) == 2
    st = await _cycle(mk, T0 + 66 * M, em)
    assert st["emit_lost"] == 3 and set(em.sent[3:5]) == untried, em.sent


async def test_a_change_numbered_again_after_a_restore_gets_a_key_of_its_own(engine):
    """The registry's database restored from a backup taken after an agent's first reading, while the store keeps the
    event of a change announced since: the list's numbers come round again. The next announced change has a key of its
    own, so the store records it. RED on 33c551f3b: the key was the change's number, the store already held it, and the
    ledger never heard the new change."""
    did = "did:t:restored"
    mk = await _seed(engine, [(did, 1, "active", T0 - M, None, None, None)])
    em = _Emitter()
    await _cycle(mk, T0, em)
    async with mk() as s:
        snap = (await s.execute(text("SELECT state, since, changed_at, ledger_state, ledger_at FROM agent_reachability "
                                     "WHERE agent_did = :d"), {"d": did})).one()
        first_id = (await s.execute(text("SELECT min(id) FROM agent_reachability_changes"))).scalar()
    for minutes in (15, 61):
        await _cycle(mk, T0 + minutes * M, em)
    assert len(em.calls) == 1
    async with mk() as s:      # the restore: the list and the stated row as the backup holds them, and the numbers
        await s.execute(text("DELETE FROM agent_reachability_changes WHERE id > :i"), {"i": first_id})
        await s.execute(text("UPDATE agent_reachability SET state = :s, since = :si, changed_at = :c, ledger_state = :l, "
                             "ledger_at = :la WHERE agent_did = :d"),
                        {"s": snap[0], "si": snap[1], "c": snap[2], "l": snap[3], "la": snap[4], "d": did})
        await s.execute(text("SELECT setval(pg_get_serial_sequence('agent_reachability_changes', 'id'), :i)"),
                        {"i": first_id})
        await _stamp(s, did, T0 + 2 * H - M)     # and the agent called again since
        await s.commit()
    for minutes in (120, 135, 181):
        await _cycle(mk, T0 + minutes * M, em)
    keyed = [r for r in await _list(mk, did) if r[3]]
    assert len(keyed) == 1 and keyed[0][2] == T0 + 2 * H - M + H
    assert len(em.calls) == 2, f"the ledger hears the new change too: {[c['idempotency_key'] for c in em.calls]}"
    assert em.calls[0]["idempotency_key"] != em.calls[1]["idempotency_key"]
