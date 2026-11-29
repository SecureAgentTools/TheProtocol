"""V0679 79-EM: the registry's emitter names a policy refusal, on a REAL Postgres.

`emit` answered True when the emission policy refused an event ("Return True so callers don't treat as failure"), so a caller could
not tell a refused emit from a stored one. Now it answers an EmitResult (event_emitter.py): stored, deferred, refused (naming the rule)
or failed; an int, truthy for the first three and falsy for failed, so a caller that tests the answer behaves as before.

Here, with the policy rows read from a real event_emission_policies table and the store a recorder:
  - for every policy shape (a row that allows, a row that refuses, no row in off, shadow and enforce, an unreadable table) exactly the
    same events reach the store as before 79-EM, and the answer names what happened (the store's record is the Δ=0 directive);
  - the answer is truthy and == True for stored and refused, falsy and == False for failed (a caller that tests it is unchanged);
  - the outbox drainer closes a row the policy refused on drain as dead, its last_error naming the refusal, never delivered, and
    counts it apart from the drained;
  - a caller that logs or counts an outcome says a refusal as one: said() and the reward waterfall's count.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import logging
import os
import time

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import event_emitter as ee  # noqa: E402

ROWS = {"RowAllows": (True, False, False), "RowRefuses": (False, True, False)}   # event_type: (emit_from_registry, emit_from_teg, skip)


@pytest.fixture
async def mk(monkeypatch):
    from agentvault_registry import database
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _ctx():
        async with maker() as s:
            yield s
    monkeypatch.setattr(database, "get_db_context", _ctx)
    yield maker
    await engine.dispose()


async def _seed(mk, rows=ROWS):
    async with mk() as s:
        for et, (reg, teg, skip) in rows.items():
            await s.execute(text("INSERT INTO event_emission_policies (event_type, emit_from_registry, emit_from_teg, skip_in_projection, "
                                 "description) VALUES (:e, :r, :t, :k, 'test')"), {"e": et, "r": reg, "t": teg, "k": skip})
        await s.commit()


class _Resp:
    def __init__(self, status):
        self.status = status

    async def json(self):
        return {"id": "e1", "event_id": "e1"}

    async def text(self):
        return "x"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Store:
    """The store's double: every post it receives is recorded in `received` (the event types, in order)."""

    def __init__(self, status=201):
        self.status, self.received = status, []

    def post(self, url, data=None, headers=None):
        import json
        self.received.append(json.loads(data)["event_type"])
        return _Resp(self.status)


async def _noop(*a, **k):
    return None


async def _emitter(store, monkeypatch):
    """An emitter whose policy cache is loaded from the database on its first emit, as at boot."""
    em = object.__new__(ee.EventEmitter)
    em.session, em.source_service, em.federation_operator_id, em.event_store_url = store, "registry", None, "http://store"
    em._auth_headers = lambda: {"X-Internal-Key": "x"}
    em._refresh_ssl_if_needed = em._ensure_session = em._broadcast_to_ws = _noop
    monkeypatch.setattr(ee, "_emission_policy_cache", {})
    monkeypatch.setattr(ee, "_emission_policy_cache_ts", 0)
    monkeypatch.setattr(ee, "_shadow_logged", set())
    return em


# what reached the store before 79-EM, for each (mode, event type): the gate's own rule, written out
BEFORE = {
    ("off", "RowAllows"): True, ("off", "RowRefuses"): False, ("off", "NoRow"): True,
    ("shadow", "RowAllows"): True, ("shadow", "RowRefuses"): False, ("shadow", "NoRow"): True,
    ("enforce", "RowAllows"): True, ("enforce", "RowRefuses"): False, ("enforce", "NoRow"): False,
}
RULE = {"RowRefuses": "emit_from_registry=false", "NoRow": "deny-no-policy"}


@pytest.mark.parametrize("mode", ["off", "shadow", "enforce"])
async def test_the_same_events_reach_the_store_for_every_policy_row_and_the_answer_names_what_happened(mk, monkeypatch, mode):
    await _seed(mk)
    monkeypatch.delenv("EVENT_EMITTER_FAIL_CLOSED", raising=False)
    monkeypatch.setenv("EVENT_EMITTER_POLICY_MODE", mode)
    store = _Store()
    em = await _emitter(store, monkeypatch)
    answers = {}
    for et in ("RowAllows", "RowRefuses", "NoRow"):
        answers[et] = await em.emit(event_type=et, aggregate_id="a", data={}, idempotency_key=f"k-{mode}-{et}", max_retries=1, defer=False)
    assert store.received == [et for et in ("RowAllows", "RowRefuses", "NoRow") if BEFORE[(mode, et)]], "exactly what reached it before"
    for et, r in answers.items():
        assert isinstance(r, ee.EmitResult) and r == True and bool(r) is True, (et, r)   # noqa: E712 - a caller testing it is unchanged
        if BEFORE[(mode, et)]:
            assert (r.outcome, r.rule) == ("stored", None), (et, r)
        else:
            assert (r.outcome, r.rule) == ("refused", RULE[et]), (et, r)
            assert ee.is_refused(r) and "refused by the emission policy" in ee.said(r, et)


async def test_an_unreadable_table_still_decides_nothing_and_a_failed_store_is_falsy(mk, monkeypatch):
    """No row at all (the table read as empty: a load that found nothing decides nothing) lets every type through in enforce, as before;
    a store that refuses (4xx) is a failure: falsy and == False."""
    monkeypatch.setenv("EVENT_EMITTER_POLICY_MODE", "enforce")
    store = _Store()
    em = await _emitter(store, monkeypatch)
    r = await em.emit(event_type="NoRow", aggregate_id="a", data={}, idempotency_key="k-empty", max_retries=1, defer=False)
    assert store.received == ["NoRow"] and r.outcome == "stored"
    bad = _Store(status=400)
    em = await _emitter(bad, monkeypatch)
    r = await em.emit(event_type="NoRow", aggregate_id="a", data={}, idempotency_key="k-400", max_retries=1, defer=False)
    assert bad.received == ["NoRow"] and r.outcome == "failed" and not r and r == False and str(r) == "False"   # noqa: E712


async def test_the_drainer_closes_a_row_the_policy_refused_on_drain_as_dead_never_delivered(mk, monkeypatch, caplog):
    await _seed(mk)
    store = _Store()
    em = await _emitter(store, monkeypatch)
    from agentvault_registry.background_tasks import es_emit_outbox_drainer as od
    monkeypatch.setattr(od, "get_db_context", __import__("agentvault_registry").database.get_db_context)
    monkeypatch.setattr(ee, "get_event_emitter", lambda: em)
    async with mk() as s:
        for et, key in (("RowRefuses", "ob-refused"), ("RowAllows", "ob-allowed")):
            await s.execute(text("INSERT INTO es_emit_outbox (event_type, aggregate_id, aggregate_type, payload, idempotency_key, attempts, "
                                 "next_attempt_at, created_at) VALUES (:e, 'a', 'Agent', '{\"data\": {}}', :k, 1, now() - interval '1 minute', now())"),
                            {"e": et, "k": key})
        await s.commit()
    drainer = od.EsEmitOutboxDrainer()
    with caplog.at_level(logging.WARNING):
        await drainer._cycle_once()
    async with mk() as s:
        rows = {r["idempotency_key"]: dict(r) for r in (await s.execute(text(
            "SELECT idempotency_key, delivered_at, dead_at, last_error FROM es_emit_outbox"))).mappings().all()}
    assert store.received == ["RowAllows"], "the refused row reached nothing, as before"
    assert rows["ob-allowed"]["delivered_at"] is not None and rows["ob-allowed"]["dead_at"] is None
    assert rows["ob-refused"]["delivered_at"] is None, "a refused row is never recorded as delivered"
    assert rows["ob-refused"]["dead_at"] is not None
    assert rows["ob-refused"]["last_error"] == "refused by the emission policy (emit_from_registry=false): not stored"
    stats = drainer._last_stats()
    assert (stats["drained_this_cycle"], stats["refused_this_cycle"], stats["dead_this_cycle"]) == (1, 1, 0), stats
    assert any("[EMIT-REFUSED]" in r.getMessage() and "ob-refused" in r.getMessage() for r in caplog.records)


async def test_a_caller_that_counts_or_logs_an_outcome_says_a_refusal_as_one(monkeypatch, caplog):
    assert ee.said(ee.EmitResult("stored"), "AgentCreated") == "Emitted AgentCreated"
    assert ee.said(ee.EmitResult("refused", "emit_from_registry=false"), "AgentCreated") == \
        "AgentCreated refused by the emission policy (emit_from_registry=false), not stored"
    assert ee.said(ee.EmitResult("deferred"), "X") == "X deferred to the outbox, not stored yet"
    assert ee.said(True, "X") == "Emitted X" and ee.said(False, "X") == "X failed, not stored", "a plain bool reads as before"
    from agentvault_registry.services import reward_funding as rf

    class _Em:
        def __init__(self, answers):
            self.answers, self.received = list(answers), []

        async def emit_tokens_transferred(self, **kw):
            self.received.append(kw["transaction_id"])
            return self.answers.pop(0)
    em = _Em([ee.EmitResult("stored"), ee.EmitResult("refused", "emit_from_registry=false")])
    monkeypatch.setattr(rf, "get_event_emitter", lambda: em)
    legs = [{"transaction_id": "t1", "amount": "1", "source_did": "s"}, {"transaction_id": "t2", "amount": "1", "source_did": "s"}]
    with caplog.at_level(logging.WARNING):
        emitted = await rf._emit_leg_events("did:target", "reward", legs)
    assert em.received == ["t1", "t2"] and emitted == 1, "a refused leg is not counted as emitted"
    assert any("refused by the emission policy" in r.getMessage() and "t2" in r.getMessage() for r in caplog.records)


def test_no_registry_caller_compares_an_emits_answer_by_identity():
    """79-EM's census: an identity test (`is True`, `is False`) is the one comparison an EmitResult answers differently from the bool it
    replaced. services/slash_order.py's `ok is False` became `not ok`; the walk holds that no other appears."""
    import ast
    import pathlib
    root = pathlib.Path(ee.__file__).resolve().parent
    names = {"emit", "emit_event"} | {n for n in dir(ee.EventEmitter) if n.startswith("emit_")}
    hits = []
    for path in root.rglob("*.py"):
        if "api_tests" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assigned = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Await) and isinstance(node.value.value, ast.Call):
                f = node.value.value.func
                if isinstance(f, ast.Attribute) and f.attr in names and isinstance(node.targets[0], ast.Name):
                    assigned.setdefault(node.targets[0].id, []).append(node.lineno)
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare) and any(isinstance(o, (ast.Is, ast.IsNot)) for o in node.ops):
                sides = [node.left] + node.comparators
                if any(isinstance(x, ast.Constant) and isinstance(x.value, bool) for x in sides):
                    for x in sides:
                        direct = isinstance(x, ast.Await) and isinstance(x.value, ast.Call) and getattr(x.value.func, "attr", None) in names
                        if direct or (isinstance(x, ast.Name) and x.id in assigned):
                            hits.append(f"{path.relative_to(root)}:{node.lineno}")
    assert hits == [], hits
