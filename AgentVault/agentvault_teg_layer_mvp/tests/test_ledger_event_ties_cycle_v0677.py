"""V0677 77-S1 (the seam, part 1): the balance outbox's REAL cycle writes the movement's reference and the unit.

Integration test of BalanceOutboxEmitter._cycle_once (its SQL and its payload) against a THROWAWAY database from
DATABASE_URL, inside its own schema, dropped at the end; the event store is a fake that keeps what it was given.

  1. a group whose journal rows carry one entry_ref is emitted with `ref` = that reference and `unit` = FRAME_CURRENCY,
     and its payload minus those two keys, its aggregate id and its idempotency key are what the cycle wrote before;
  2. a group with no entry_ref has no `ref`, a group whose rows carry two references has none (no single movement);
  3. a TEG with no FRAME_CURRENCY writes no `unit` (never a guessed default);
  4. the fx mover stamps each leg's own idempotency key as the journal's entry_ref, in the leg's own transaction
     (TransferService.execute_transfer's entry_ref): an fx/move leg under key K, called through the function the route
     calls (endpoints_treasury.fx_move) with a REAL session on the TEG's real tables and the journal's real trigger,
     leaves journal rows with entry_ref = K and entry_type 'transfer' (the type it always had), and its outbox event
     carries `ref` = K and `unit`, with key, txid, frame, entries, net and kind what the event without the reference is;
     a plain transfer in the same test leaves no entry_ref and no `ref`; a replay of K moves nothing and writes no row;
  5. a plain transfer's statement list is unchanged: the same transfer with an entry_ref runs exactly one statement
     more (the set_config of teg.entry_ref, after the record's commit and before the balance updates), and without it
     none of its statements names teg.entry_ref.

Mutation-verify: with `j.entry_ref` taken out of SELECT_GROUPS_SQL the cycle fails to unpack (the column count is
the contract), and with the `ref` argument dropped from the cycle's ledger_event_data call test 1 FAILS.
RED before the change: no event carries `ref` or `unit`; before the fx mover's change an fx leg's journal rows
carry no entry_ref and execute_transfer takes no entry_ref. Runner exits non-zero on any failure.

Run:  python tests/test_ledger_event_ties_cycle_v0677.py   (inside a container with the TEG deps, PYTHONPATH naming src)
"""
import asyncio
import os
import re
import sys
import uuid
from decimal import Decimal
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"   # the tree this test sits in (the image's /app, or a checkout)
if _SRC.is_dir():
    sys.path.insert(0, str(_SRC))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from teg_core_service import redis_client  # noqa: E402
from teg_core_service.core import balance_outbox as bo  # noqa: E402
from teg_core_service.core import ledger_health as lh  # noqa: E402
from teg_core_service.database import db_session  # noqa: E402

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

TEG = "teg-ties-test"
_raw = os.environ.get("DATABASE_URL") or os.environ["DATABASE_URL_SYNC"]
DB_URL = re.sub(r"^postgresql(\+\w+)?://", "postgresql+asyncpg://", _raw)
OLD_KEYS = ["txid", "frame", "entries", "net", "kind"]


def _journal_ddl() -> list:
    """The journal's REAL table and indexes, cut from the migration the TEG runs (never a copy that can drift)."""
    here = Path(__file__).resolve().parents[1]
    for cand in (here / "src" / "teg_core_service" / "migrations" / "balance_journal.sql",
                 Path("/app/src/teg_core_service/migrations/balance_journal.sql")):
        if cand.is_file():
            sql = cand.read_text()
            break
    else:
        raise AssertionError("balance_journal.sql not found in the repo or image layout")
    table = re.search(r"CREATE TABLE IF NOT EXISTS balance_ledger_journal \(.*?\n\);", sql, re.S).group(0)
    assert "entry_ref" in table, "the journal has no entry_ref column: there is nothing to export"
    indexes = re.findall(r"CREATE INDEX IF NOT EXISTS [^;]+;", sql)
    return [re.sub(r"--[^\n]*", "", table)] + indexes


def _run(coro):
    """A private loop, closed after: asyncio.run() would unset the thread's loop for whatever runs next."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class FakeRedis:
    def __init__(self):
        self.store = {}

    async def set(self, key, value, ex=None):
        self.store[key] = value
        return True

    async def get(self, key):
        return self.store.get(key)


class FakeStore:
    """The event store: answers 201 and keeps every emit's (event_type, aggregate_id, data, idempotency_key)."""

    def __init__(self):
        self.emits = []
        self.last_status = None

    async def emit(self, event_type, aggregate_id, data, aggregate_type="Agent", metadata=None, idempotency_key=None):
        self.emits.append({"event_type": event_type, "aggregate_id": aggregate_id, "aggregate_type": aggregate_type,
                           "data": data, "idempotency_key": idempotency_key})
        self.last_status = 201
        return True

    def by_txid(self):
        return {e["data"]["txid"]: e for e in self.emits}


async def _insert(c, agent, txid, dl, etype="transfer", ref=None):
    await c.execute(text(
        "INSERT INTO balance_ledger_journal (agent_id, txid, delta_liquid, new_liquid, entry_type, entry_ref) "
        "VALUES (:a, :t, :d, 0, :e, :r)"),
        {"a": agent, "t": txid, "d": Decimal(str(dl)), "e": etype, "r": ref})


async def _transfer(c, txid, refs=(None, None, None), etype="transfer"):
    """One transfer = three rows in one transaction (sender, receiver, fee collector), each with its own entry_ref."""
    await _insert(c, f"did:s{txid}", txid, -10, etype, refs[0])
    await _insert(c, f"did:r{txid}", txid, 9, etype, refs[1])
    await _insert(c, "teg:system:fee_collector", txid, 1, etype, refs[2])


async def _with_outbox(body):
    schema = f"tie_{uuid.uuid4().hex[:10]}"
    admin = create_async_engine(DB_URL)
    async with admin.begin() as c:
        await c.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_async_engine(DB_URL, connect_args={"server_settings": {"search_path": schema}})
    saved = (db_session.AsyncSessionLocal, redis_client.get_redis, os.environ.get("FRAME_CURRENCY"))
    fake_redis = FakeRedis()

    async def _get_redis():
        return fake_redis
    try:
        async with eng.begin() as c:
            for stmt in _journal_ddl():
                await c.execute(text(stmt))
        db_session.AsyncSessionLocal = async_sessionmaker(eng, expire_on_commit=False)
        redis_client.get_redis = _get_redis
        ob = bo.BalanceOutboxEmitter()
        ob.teg_id = TEG
        ob._health = lh.HealthTracker(thresholds=lh.Thresholds(), interval_s=5.0)
        store = FakeStore()
        ob._emitter = store
        return await body(eng, ob, store)
    finally:
        db_session.AsyncSessionLocal, redis_client.get_redis = saved[0], saved[1]
        if saved[2] is None:
            os.environ.pop("FRAME_CURRENCY", None)
        else:
            os.environ["FRAME_CURRENCY"] = saved[2]
        await eng.dispose()
        async with admin.begin() as c:
            await c.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


async def _first_ids(eng):
    async with eng.connect() as c:
        return {r[0]: r[1] for r in (await c.execute(text(
            "SELECT txid, MIN(id) FROM balance_ledger_journal GROUP BY txid"))).all()}


def test_a_referenced_group_carries_its_reference_and_unit_and_nothing_else_changes():
    async def body(eng, ob, store):
        os.environ["FRAME_CURRENCY"] = "ecu"
        ref = "7c1d5a4e-0b6f-4a8e-9c21-3e5f6a7b8c9d"
        async with eng.begin() as c:
            await _transfer(c, 1000, refs=(ref, ref, ref), etype="cross_teg_credit")
        first = await _first_ids(eng)
        await ob._cycle_once()
        e = store.by_txid()[1000]
        key = bo.ledger_event_key(TEG, 1000, first[1000], False)
        assert e["event_type"] == "LedgerBalanceChanged" and e["aggregate_type"] == "Ledger", e
        assert e["idempotency_key"] == key and e["aggregate_id"] == key, ("the key and the aggregate are unchanged", e)
        d = e["data"]
        assert list(d)[:5] == OLD_KEYS and set(d) == set(OLD_KEYS) | {"ref", "unit"}, d
        assert d["ref"] == ref and d["unit"] == "ECU", d
        assert d["txid"] == 1000 and d["frame"] == TEG and d["kind"] == "cross_teg_credit", d
        assert Decimal(d["net"]) == Decimal("0"), d
        assert [x["agent_did"] for x in d["entries"]] == ["did:s1000", "did:r1000", "teg:system:fee_collector"], d
        assert [Decimal(x["delta_liquid"]) for x in d["entries"]] == [Decimal(-10), Decimal(9), Decimal(1)], d
        assert set(d["entries"][0]) == {"agent_did", "delta_liquid", "delta_staked"}, "an entry is unchanged"
    _run(_with_outbox(body))


def test_no_reference_or_two_references_leave_the_reference_out():
    async def body(eng, ob, store):
        os.environ["FRAME_CURRENCY"] = "ACU"
        async with eng.begin() as c:
            await _transfer(c, 2000)                                     # no row names a reference
            await _transfer(c, 2001, refs=("xfer-a", None, None))        # one row names one: the group's reference
            await _transfer(c, 2002, refs=("xfer-a", "xfer-b", None))    # two references in one group
        await ob._cycle_once()
        got = store.by_txid()
        assert "ref" not in got[2000]["data"] and got[2000]["data"]["unit"] == "ACU", got[2000]
        assert got[2001]["data"]["ref"] == "xfer-a", got[2001]
        assert "ref" not in got[2002]["data"], ("two references tie no single movement", got[2002])
    _run(_with_outbox(body))


def test_a_teg_with_no_unit_names_none():
    async def body(eng, ob, store):
        os.environ.pop("FRAME_CURRENCY", None)
        async with eng.begin() as c:
            await _transfer(c, 3000, refs=("xfer-c", "xfer-c", "xfer-c"))
        await ob._cycle_once()
        d = store.by_txid()[3000]["data"]
        assert "unit" not in d and d["ref"] == "xfer-c", d
    _run(_with_outbox(body))


# ── 4 and 5: the fx mover stamps its leg's key, on the TEG's real tables ───────────────────────────────────────────
RESERVE = "did:theprotocol:teg_system_fx_reserve"
RECEIVER = "did:theprotocol:fx-ties-receiver"
SENDER = "did:theprotocol:fx-ties-sender"
FEECOLL = "teg:system:fee_collector"
TREASURY = "did:theprotocol:teg_system_treasury"
FXREF_LIVE = ("CREATE UNIQUE INDEX IF NOT EXISTS uq_teg_tx_fxref_live ON teg_transactions (attached_message) "
              "WHERE attached_message LIKE 'fxref:%' AND status IN ('pending', 'completed') "
              "AND timestamp > '2026-06-13T00:00:00+00:00'")


def _journal_sql() -> str:
    """The journal migration the TEG runs at boot, whole: the table, its indexes, the trigger function and the trigger."""
    here = Path(__file__).resolve().parents[1]
    for cand in (here / "src" / "teg_core_service" / "migrations" / "balance_journal.sql",
                 Path("/app/src/teg_core_service/migrations/balance_journal.sql")):
        if cand.is_file():
            return cand.read_text()
    raise AssertionError("balance_journal.sql not found in the repo or image layout")


async def _with_teg(body):
    """The TEG's own tables (its models), the journal's real trigger and the fxref index, in a schema of their own; a
    REAL sync session for the movers and the outbox on the same schema."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from teg_core_service.core.db_url import sync_engine_url
    from teg_core_service.database.models import AgentTEGProfile, Base, SystemConfig
    from teg_core_service.api.v1 import endpoints_treasury as tr
    schema = f"fxt_{uuid.uuid4().hex[:10]}"
    sync_raw = os.environ.get("DATABASE_URL_SYNC") or _raw
    admin = create_engine(sync_engine_url(sync_raw))
    with admin.begin() as c:
        c.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(sync_engine_url(sync_raw), connect_args={"options": f"-csearch_path={schema}"})
    aeng = create_async_engine(DB_URL, connect_args={"server_settings": {"search_path": schema}})
    saved = (db_session.AsyncSessionLocal, redis_client.get_redis, os.environ.get("FRAME_CURRENCY"), tr.require_ledger)
    fake_redis = FakeRedis()

    async def _get_redis():
        return fake_redis

    async def _ledger_ok(*a, **k):
        return None
    try:
        Base.metadata.create_all(eng)
        with eng.begin() as c:
            c.exec_driver_sql(_journal_sql())
            c.execute(text(FXREF_LIVE))
        Session = sessionmaker(bind=eng)
        db = Session()
        try:
            for aid, b in [(RESERVE, 100), (RECEIVER, 0), (SENDER, 50), (FEECOLL, 0), (TREASURY, 1000)]:
                db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(str(b)), audited_balance=Decimal(str(b)),
                                       locked_balance=Decimal("0"), wrapped_balance=Decimal("0"),
                                       reputation_score=0, account_status="active"))
            db.add(SystemConfig(key="fee_collection_address", value=FEECOLL))
            db.add(SystemConfig(key="treasury_did", value=TREASURY))
            db.commit()
            db.execute(text("UPDATE balance_ledger_journal SET emitted_at = now()"))   # the seed's rows are history
            db.commit()
        finally:
            db.close()
        db_session.AsyncSessionLocal = async_sessionmaker(aeng, expire_on_commit=False)
        redis_client.get_redis = _get_redis
        tr.require_ledger = _ledger_ok
        ob = bo.BalanceOutboxEmitter()
        ob.teg_id = TEG
        ob._health = lh.HealthTracker(thresholds=lh.Thresholds(), interval_s=5.0)
        store = FakeStore()
        ob._emitter = store
        return await body(eng, Session, tr, ob, store)
    finally:
        db_session.AsyncSessionLocal, redis_client.get_redis, tr.require_ledger = saved[0], saved[1], saved[3]
        if saved[2] is None:
            os.environ.pop("FRAME_CURRENCY", None)
        else:
            os.environ["FRAME_CURRENCY"] = saved[2]
        await aeng.dispose()
        eng.dispose()
        with admin.begin() as c:
            c.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _journal(eng, where="", params=None):
    with eng.connect() as c:
        return [tuple(r) for r in c.execute(text(
            "SELECT txid, agent_id, delta_liquid, entry_type, entry_ref, (emitted_at IS NULL) FROM balance_ledger_journal "
            + where + " ORDER BY id"), params or {}).all()]


def test_the_fx_mover_stamps_its_legs_key_and_the_event_carries_it():
    async def body(eng, Session, tr, ob, store):
        from teg_core_service.database.crud import TransferService
        os.environ["FRAME_CURRENCY"] = "acu"
        key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{uuid.uuid4()}:leg2-credit"))
        db = Session()
        try:
            req = tr.FxMoveRequest(from_did="@fx_reserve", to_did=RECEIVER, amount=Decimal("9.5"),
                                   reason="fx_swap_credit", idempotency_key=key)
            moved = await tr.fx_move(request=req, is_admin=True, db=db)
            assert moved.status == "completed" and moved.idempotent_replay is False, moved
            plain = TransferService.execute_transfer(db=db, sender_id=SENDER, receiver_id=RECEIVER,
                                                     amount=Decimal("3"), fee_amount=Decimal("0"))
            assert plain.status.value == "completed", plain.status
        finally:
            db.close()
        rows = [r for r in _journal(eng) if r[5]]                     # the rows the two movements wrote
        fx_rows = [r for r in rows if r[1] in (RESERVE,) or (r[1] == RECEIVER and r[2] == Decimal("9.5"))]
        fx_txid = {r[0] for r in fx_rows}
        assert len(fx_txid) == 1 and len(fx_rows) == 2, rows
        plain_rows = [r for r in rows if r[0] not in fx_txid]
        assert len(plain_rows) == 2, rows
        assert all(r[4] == key for r in fx_rows), ("the leg's own key is the journal's entry_ref", fx_rows)
        assert all(r[3] == "transfer" for r in fx_rows), ("the leg's entry_type is what it was: 'transfer'", fx_rows)
        assert all(r[4] is None and r[3] == "transfer" for r in plain_rows), ("a plain transfer names nothing", plain_rows)

        await ob._cycle_once()
        got = store.by_txid()
        (fx_txid,) = fx_txid
        e = got[fx_txid]
        d = e["data"]
        assert d["ref"] == key and d["unit"] == "ACU", d
        with eng.connect() as c:
            first = c.execute(text("SELECT min(id) FROM balance_ledger_journal WHERE txid = :t"), {"t": fx_txid}).scalar()
        assert e["idempotency_key"] == e["aggregate_id"] == bo.ledger_event_key(TEG, fx_txid, first, False), e
        entries = [{"agent_did": r[1], "delta_liquid": str(Decimal(str(r[2]))), "delta_staked": str(Decimal("0"))}
                   for r in fx_rows]
        without = bo.ledger_event_data(txid=fx_txid, frame=TEG, entries=entries, net=str(sum(Decimal(x["delta_liquid"])
                                       for x in entries)), kind="transfer", unit="ACU")
        assert {k: v for k, v in d.items() if k != "ref"} == without, (d, without)
        assert d["kind"] == "transfer" and Decimal(d["net"]) == 0, d
        (plain_txid,) = {r[0] for r in plain_rows}
        assert "ref" not in got[plain_txid]["data"] and got[plain_txid]["data"]["kind"] == "transfer", got[plain_txid]

        # a replay of the same key moves nothing and writes no second journal row
        before = _journal(eng)
        db = Session()
        try:
            again = await tr.fx_move(request=req, is_admin=True, db=db)
        finally:
            db.close()
        assert again.idempotent_replay is True and again.transaction_id == moved.transaction_id, again
        assert _journal(eng) == before, "the replay wrote a journal row"
        store.emits.clear()
        await ob._cycle_once()
        assert store.emits == [], "nothing new for the outbox after the replay"
    _run(_with_teg(body))


def test_a_plain_transfer_runs_the_statements_it_always_ran():
    async def body(eng, Session, tr, ob, store):
        from sqlalchemy import event
        from teg_core_service.database.crud import TransferService
        seen = []

        def _keep(conn, cursor, statement, parameters, context, executemany):
            seen.append(" ".join(statement.split()))
        event.listen(eng, "before_cursor_execute", _keep)

        def run(**kw):
            seen.clear()
            db = Session()
            try:
                TransferService.execute_transfer(db=db, sender_id=SENDER, receiver_id=RECEIVER, amount=Decimal("1"),
                                                 fee_amount=Decimal("0"), **kw)
            finally:
                db.close()
            return list(seen)
        plain = run()
        stamped = run(entry_ref="k" * 200)
        event.remove(eng, "before_cursor_execute", _keep)
        assert not any("teg.entry_ref" in st for st in plain), plain
        extra = [st for st in stamped if "teg.entry_ref" in st]
        assert len(extra) == 1 and len(stamped) == len(plain) + 1, (plain, stamped)
        assert [st for st in stamped if st not in extra] == plain, "the plain transfer's statements, in their order"
        i = stamped.index(extra[0])
        assert any("teg.entry_type" in st for st in stamped[:i]), "after the entry_type tag (the record committed before)"
        assert any(st.startswith("UPDATE agent_teg_profiles") for st in stamped[i + 1:]), "before the balance updates"
        assert [r[4] for r in _journal(eng, "WHERE entry_ref IS NOT NULL AND emitted_at IS NULL")] == ["k" * 160] * 2, \
            "the reference is cut to the journal column's width"
    _run(_with_teg(body))


def test_the_boot_patch_takes_every_argument_of_the_base():
    """patch_transfer_service (transfer_service_enhanced.py) puts EnhancedTransferService behind every module's TransferService
    at boot. An argument the base takes and the override does not is a TypeError at every route that passes it: teg0677
    answered 500 on every fx/move leg (entry_ref, 77-S1). Every overridden method takes every argument of the base."""
    import inspect
    from teg_core_service.database.crud import TransferService as Base
    from teg_core_service.transfer_service_enhanced import EnhancedTransferService as Enh
    for name in ("execute_transfer", "execute_issuance"):
        base = set(inspect.signature(getattr(Base, name)).parameters)
        enh = set(inspect.signature(getattr(Enh, name)).parameters)
        assert base <= enh, (name, sorted(base - enh))


def test_the_fx_route_through_the_service_the_teg_boots_with_stamps_its_legs_key():
    """The route as the running TEG serves it: patch_transfer_service applied (event_store_integration does it at boot), then
    fx_move on a REAL session. On teg0677 as built this raised TypeError (entry_ref) before any transfer."""
    import sys as _sys
    from teg_core_service import transfer_service_enhanced as tse
    from teg_core_service.database import crud
    original = crud.TransferService
    currency = os.environ.get("FRAME_CURRENCY")   # set by the body below; restored here as well as by _with_teg
    tse.patch_transfer_service()

    async def body(eng, Session, tr, ob, store):
        assert tr.TransferService is tse.EnhancedTransferService       # the route's real service, as at boot
        os.environ["FRAME_CURRENCY"] = "acu"
        key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{uuid.uuid4()}:leg1-lock"))
        db = Session()
        try:
            req = tr.FxMoveRequest(from_did=SENDER, to_did="@fx_reserve", amount=Decimal("4.25"),
                                   reason="fx_swap_lock", idempotency_key=key)
            moved = await tr.fx_move(request=req, is_admin=True, db=db)
            assert moved.status == "completed", moved
        finally:
            db.close()
        rows = [r for r in _journal(eng) if r[5]]
        assert len(rows) == 2 and all(r[4] == key for r in rows), ("the leg's own key on both rows", rows)
        assert sorted(r[2] for r in rows) == [Decimal("-4.25"), Decimal("4.25")], rows
    try:
        _run(_with_teg(body))
    finally:
        for m in list(_sys.modules.values()):
            if getattr(m, "TransferService", None) is tse.EnhancedTransferService:
                setattr(m, "TransferService", original)
        if currency is None:
            os.environ.pop("FRAME_CURRENCY", None)
        else:
            os.environ["FRAME_CURRENCY"] = currency


TESTS = [
    test_a_referenced_group_carries_its_reference_and_unit_and_nothing_else_changes,
    test_no_reference_or_two_references_leave_the_reference_out,
    test_a_teg_with_no_unit_names_none,
    test_the_fx_mover_stamps_its_legs_key_and_the_event_carries_it,
    test_a_plain_transfer_runs_the_statements_it_always_ran,
    test_the_boot_patch_takes_every_argument_of_the_base,
    test_the_fx_route_through_the_service_the_teg_boots_with_stamps_its_legs_key,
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
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)

