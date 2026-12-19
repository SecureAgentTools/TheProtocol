"""86-E0 (ES-0): the outbox measures how long a balance change waits before the store holds it.

WHY. The event store design (sessionlogs2026/handins_v0686/86-ES_DESIGN.md, sections 2 and 6) reads the money writes' wait
from the TEG, and the TEG had no number for it: the journal rows carry `changed_at` and `emitted_at`, and nothing took their
difference. The stamp step now reads it from its own statement (RETURNING, one query as before) and observes it per row in
`teg_balance_outbox_wait_seconds`, labelled by TEG.

What the tests pin, on a REAL Postgres (the journal's own table, cut from the migration) inside a throwaway schema:
  - the rows the stamp names are stamped as before (one emitted_at, the transaction's time), a row it does not name is not
    stamped and not observed;
  - each stamped row is observed once, with its own wait (emitted_at - changed_at): three rows changed 3 s, 1 s and 7 s ago
    add up to 11 s, three observations, in the right TEG's series;
and with a FAKE session, so a failure can be forced:
  - a result that cannot be read never fails the stamp (the commit still happens, nothing is observed);
  - a series that cannot be written never fails the stamp;
and on the source:
  - the cycle stamps through `_stamp_emitted`, only when something was emitted, and no other statement in the module sets
    emitted_at;
  - the series carries the name and the label the design reads.

Run:  python tests/test_balance_outbox_wait_v0686e0.py   (inside a container with the TEG deps; DATABASE_URL = a throwaway
Postgres). Prints "<passed>/<total> passed", exits non-zero on a failure.
RED on the V0685 tip 60a86699b: there is no `_stamp_emitted`, no STAMP_SQL and no wait series, so every test fails.
"""
import asyncio
import ast
import os
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, "/app")
os.environ.setdefault("TEG_ID", "teg-e0")

from prometheus_client import REGISTRY  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from src.teg_core_service.core import balance_outbox as bo  # noqa: E402

TEG = "teg-e0"
_raw = os.environ.get("DATABASE_URL") or os.environ["DATABASE_URL_SYNC"]
DB_URL = re.sub(r"^postgresql(\+\w+)?://", "postgresql+asyncpg://", _raw)
SRC = Path(bo.__file__)


def _journal_ddl() -> list:
    """The journal's REAL table, cut from the migration the TEG runs (never a copy that can drift)."""
    here = Path(__file__).resolve().parents[1]
    for cand in (here / "src" / "teg_core_service" / "migrations" / "balance_journal.sql",
                 Path("/app/src/teg_core_service/migrations/balance_journal.sql")):
        if cand.is_file():
            sql = cand.read_text()
            break
    else:
        raise AssertionError("balance_journal.sql not found in the repo or image layout")
    table = re.search(r"CREATE TABLE IF NOT EXISTS balance_ledger_journal \(.*?\n\);", sql, re.S).group(0)
    return [re.sub(r"--[^\n]*", "", table)]


def _run(coro):
    """A private loop, closed after: asyncio.run() would unset the thread's loop for whatever runs next."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _with_schema(body):
    schema = f"obw_{uuid.uuid4().hex[:10]}"
    admin = create_async_engine(DB_URL)
    async with admin.begin() as c:
        await c.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_async_engine(DB_URL, connect_args={"server_settings": {"search_path": schema}})
    try:
        async with eng.begin() as c:
            for stmt in _journal_ddl():
                await c.execute(text(stmt))
        return await body(eng)
    finally:
        await eng.dispose()
        async with admin.begin() as c:
            await c.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


async def _insert(c, agent, txid, age_s):
    """An unemitted row whose change happened `age_s` seconds ago."""
    row = await c.execute(text(
        "INSERT INTO balance_ledger_journal (agent_id, txid, changed_at, delta_liquid, new_liquid, entry_type) "
        "VALUES (:a, :t, now() - make_interval(secs => :age), 1, 1, 'transfer') RETURNING id"),
        {"a": agent, "t": txid, "age": float(age_s)})
    return row.scalar_one()


def _sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels or None) or 0.0


def _emitter():
    return bo.BalanceOutboxEmitter()


def test_the_named_rows_are_stamped_and_each_is_observed_with_its_own_wait():
    async def body(eng):
        factory = async_sessionmaker(eng, expire_on_commit=False)
        async with eng.begin() as c:
            ids = [await _insert(c, "did:a", 10, 3.0), await _insert(c, "did:b", 10, 1.0), await _insert(c, "did:c", 11, 7.0)]
            other = await _insert(c, "did:z", 12, 5.0)           # not named: must stay unemitted and unobserved
        n0 = _sample("teg_balance_outbox_wait_seconds_count", teg_id=TEG)
        s0 = _sample("teg_balance_outbox_wait_seconds_sum", teg_id=TEG)
        await _emitter()._stamp_emitted(factory, ids)
        async with eng.connect() as c:
            stamped = (await c.execute(text("SELECT id, emitted_at IS NOT NULL, emitted_at FROM balance_ledger_journal ORDER BY id"))).all()
        by_id = {r[0]: r for r in stamped}
        assert all(by_id[i][1] for i in ids), stamped
        assert not by_id[other][1], "a row the stamp did not name was stamped"
        assert len({by_id[i][2] for i in ids}) == 1, "the named rows share one emitted_at (the transaction's time), as before"
        n = _sample("teg_balance_outbox_wait_seconds_count", teg_id=TEG) - n0
        s = _sample("teg_balance_outbox_wait_seconds_sum", teg_id=TEG) - s0
        assert n == 3, n
        assert 10.9 <= s <= 12.5, f"3 + 1 + 7 seconds, read {s}"
    _run(_with_schema(body))


def test_the_wait_goes_to_the_series_of_its_own_teg():
    async def body(eng):
        factory = async_sessionmaker(eng, expire_on_commit=False)
        async with eng.begin() as c:
            ids = [await _insert(c, "did:a", 20, 2.0)]
        em = _emitter()
        em.teg_id = "teg-other"
        a0 = _sample("teg_balance_outbox_wait_seconds_count", teg_id="teg-other")
        b0 = _sample("teg_balance_outbox_wait_seconds_count", teg_id=TEG)
        await em._stamp_emitted(factory, ids)
        assert _sample("teg_balance_outbox_wait_seconds_count", teg_id="teg-other") - a0 == 1
        assert _sample("teg_balance_outbox_wait_seconds_count", teg_id=TEG) - b0 == 0
    _run(_with_schema(body))


class FakeResult:
    def __init__(self, rows=None, error=None):
        self.rows, self.error = rows or [], error

    def fetchall(self):
        if self.error:
            raise self.error
        return self.rows


class FakeDb:
    def __init__(self, result):
        self.result, self.committed, self.statements = result, False, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, stmt, params=None):
        self.statements.append((stmt, params))
        return self.result

    async def commit(self):
        self.committed = True


def test_a_result_that_cannot_be_read_never_fails_the_stamp():
    db = FakeDb(FakeResult(error=RuntimeError("cursor is closed")))
    n0 = _sample("teg_balance_outbox_wait_seconds_count", teg_id=TEG)
    _run(_emitter()._stamp_emitted(lambda: db, [1, 2, 3]))
    assert db.committed, "the stamp was not committed"
    assert db.statements and db.statements[0][1] == {"ids": [1, 2, 3]}
    assert _sample("teg_balance_outbox_wait_seconds_count", teg_id=TEG) == n0, "an unreadable result was observed"


def test_a_series_that_cannot_be_written_never_fails_the_stamp():
    db = FakeDb(FakeResult(rows=[(1.5,), (2.5,)]))

    class Broken:
        def labels(self, **kw):
            raise OSError("metrics directory full")

    saved = bo.OUTBOX_WAIT_SECONDS
    bo.OUTBOX_WAIT_SECONDS = Broken()
    try:
        _run(_emitter()._stamp_emitted(lambda: db, [1, 2]))
    finally:
        bo.OUTBOX_WAIT_SECONDS = saved
    assert db.committed


def test_the_cycle_stamps_through_the_helper_only_when_something_was_emitted():
    tree = ast.parse(SRC.read_text())
    cycle = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_cycle_once")
    guarded = [n for n in ast.walk(cycle) if isinstance(n, ast.If) and ast.unparse(n.test) == "emitted_ids"]
    assert guarded, "the stamp is not guarded by `if emitted_ids`"
    assert any("self._stamp_emitted(AsyncSessionLocal, emitted_ids)" in ast.unparse(n) for n in guarded)
    # nothing else in the module sets emitted_at: the stamp is ONE statement
    sets = re.findall(r"SET\s+emitted_at", SRC.read_text())
    assert len(sets) == 1, f"{len(sets)} statements set emitted_at"
    assert re.search(r"WHERE id IN :ids\b", bo.STAMP_SQL.text), "the stamp names its rows by id, as before"


def test_the_series_carries_the_name_and_the_label_the_design_reads():
    assert bo.OUTBOX_WAIT_SECONDS._name == "teg_balance_outbox_wait_seconds"
    assert tuple(bo.OUTBOX_WAIT_SECONDS._labelnames) == ("teg_id",)
    assert bo.OUTBOX_WAIT_SECONDS._upper_bounds[0] <= 0.25 and 5.0 in bo.OUTBOX_WAIT_SECONDS._upper_bounds
    assert bo.OUTBOX_WAIT_SECONDS._upper_bounds[-2] >= 60.0, "a long outage must land in a bucket, not only in +Inf"


TESTS = [
    test_the_named_rows_are_stamped_and_each_is_observed_with_its_own_wait,
    test_the_wait_goes_to_the_series_of_its_own_teg,
    test_a_result_that_cannot_be_read_never_fails_the_stamp,
    test_a_series_that_cannot_be_written_never_fails_the_stamp,
    test_the_cycle_stamps_through_the_helper_only_when_something_was_emitted,
    test_the_series_carries_the_name_and_the_label_the_design_reads,
]

if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e!r}")
            traceback.print_exc()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
