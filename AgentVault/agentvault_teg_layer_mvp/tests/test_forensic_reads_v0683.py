"""V0683 83-TR: the TEG's forensic reads for this frame's registry (api/v1/endpoints_forensics.py) and the journal index.

What the registry's outflow walk reads here, and what each read must never do:
  outflows   the transactions an account sent to ANOTHER account in its window, oldest first, every status, the cap
             named (truncated); a row whose receiver is its sender (an inbound cross-TEG credit, a lock) is not an outflow
  rows       transactions by id and by attached message (an FX leg's fxref:<key>), each once, the ids not found named; of one
             sender's transfers of one amount to one receiver where asked, chosen before the cap (V0691 91-PC)
  journal    the balance before the window (the last row before `since`) and the rows inside it, oldest first
  read only  every request's transaction is READ ONLY under a statement timeout: a write inside it is refused by Postgres
  isolation  an account whose read fails is named with its error and the next account still answers (its savepoint)
  scope      only this frame's own services reach the routes (a peer frame and another owner are refused)
  census     the three POST routes are classified as moving nothing (core/ledger_gate NO_VALUE)
  index      alembic 0013 builds ix_blj_agent_changed (valid), does nothing when it exists, and does nothing on a database
             with no journal yet; downgrade drops it; under the database's own statement timeout both still finish, after
             waiting longer than it for a writer that holds the journal
  startup    balance_journal.sql builds the index only on an empty journal (a new TEG), never on one with rows

Integration test (real Postgres, the route functions called with a real session) against a THROWAWAY database
(DATABASE_URL), never a production schema. RED on the V0682 tip (a5ab1de62): the module does not exist. Runner style
(python tests/test_forensic_reads_v0683.py) for the CI job's "<passed>/<total> passed".
"""
import os
import signal
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine, text                                        # noqa: E402
from sqlalchemy.exc import DBAPIError                                             # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402

from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
from src.teg_core_service.database.models import Base                             # noqa: E402
import src.teg_core_service.api.v1.endpoints_forensics as fr                      # noqa: E402
from src.teg_core_service.core import internal_auth as ia                         # noqa: E402
from src.teg_core_service.core import ledger_gate as lg                           # noqa: E402

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)
JOURNAL_SQL = os.path.join(os.path.dirname(fr.__file__), "..", "..", "migrations", "balance_journal.sql")

A = "did:theprotocol:eu.test:aaaa"
B = "did:theprotocol:eu.test:bbbb"
C = "did:theprotocol:eu.test:cccc"
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def seed():
    Base.metadata.drop_all(engine)
    with engine.begin() as c:
        c.exec_driver_sql("DROP TABLE IF EXISTS balance_ledger_journal CASCADE")
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.exec_driver_sql(open(JOURNAL_SQL).read())
        rows = [
            # id, sender, receiver, amount, fee, status, type, minute, message
            ("t-before", A, B, "5", "0", "completed", "transfer", -10, None),
            ("t-1", A, B, "10", "0.05", "completed", "transfer", 1, "first"),
            ("t-self", A, A, "3", "0", "completed", "cross_teg_receive", 2, None),
            ("t-lock", A, A, "0", "0", "completed", "lock", 2.5, None),
            ("t-2", A, C, "4", "0.02", "failed", "transfer", 3, None),
            ("t-3", A, "did:theprotocol:teg_system_fx_reserve", "2", "0", "completed", "fx_fx_swap_lock", 4, "fxref:k-1"),
            ("t-other", B, C, "1", "0", "completed", "transfer", 5, None),
            ("t-after", A, B, "7", "0", "completed", "transfer", 90, None),
        ]
        for tid, s, r, amt, fee, st, ty, m, msg in rows:
            c.execute(text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, "
                           "fee_amount, status, transaction_type, timestamp, attached_message) VALUES "
                           "(:t, :s, :r, :a, :f, CAST(:st AS transactionstatus), :ty, :ts, :m)"),
                      {"t": tid, "s": s, "r": r, "a": Decimal(amt), "f": Decimal(fee), "st": st, "ty": ty,
                       "ts": at(m), "m": msg})
        c.exec_driver_sql("ALTER TABLE balance_ledger_journal DISABLE TRIGGER USER")
        for m, d, liquid in ((-30, "100", "100"), (-10, "-5", "95"), (1, "-10.05", "84.95"), (2, "3", "87.95"),
                             (4, "-2", "85.95"), (90, "-7", "78.95")):
            c.execute(text("INSERT INTO balance_ledger_journal (agent_id, changed_at, delta_liquid, new_liquid, entry_type) "
                           "VALUES (:a, :t, :d, :l, 'transfer')"), {"a": A, "t": at(m), "d": Decimal(d), "l": Decimal(liquid)})


def window(agent, since, until):
    return fr.AccountWindow(agent_id=agent, since=since, until=until)


def test_outflows_are_what_an_account_sent_to_another_oldest_first():
    db = SessionLocal()
    try:
        out = fr.forensic_outflows(fr.OutflowsRequest(accounts=[window(A, at(0), at(60)), window(B, at(0), at(60))]),
                                   True, db)
    finally:
        db.close()
    a, b = out["accounts"]
    assert [r["transaction_id"] for r in a["rows"]] == ["t-1", "t-2", "t-3"], a
    assert a["truncated"] is False and a["agent_id"] == A
    r1 = a["rows"][0]
    assert (r1["sender"], r1["receiver"], Decimal(r1["amount"]), Decimal(r1["fee"]), r1["status"], r1["type"]) == \
        (A, B, Decimal("10"), Decimal("0.05"), "completed", "transfer"), r1
    assert a["rows"][1]["status"] == "failed" and a["rows"][2]["attached_message"] == "fxref:k-1"
    assert [r["transaction_id"] for r in b["rows"]] == ["t-other"], b


def test_outflows_name_the_cap_they_reached():
    db = SessionLocal()
    try:
        out = fr.forensic_outflows(fr.OutflowsRequest(accounts=[window(A, at(0), at(60))], limit=2), True, db)
    finally:
        db.close()
    a = out["accounts"][0]
    assert [r["transaction_id"] for r in a["rows"]] == ["t-1", "t-2"] and a["truncated"] is True, a


def test_rows_by_id_and_attached_message_each_once_and_the_missing_named():
    db = SessionLocal()
    try:
        out = fr.forensic_rows(fr.RowsRequest(transaction_ids=["t-1", "t-3", "nope"], attached_messages=["fxref:k-1"]),
                               True, db)
    finally:
        db.close()
    assert sorted(r["transaction_id"] for r in out["rows"]) == ["t-1", "t-3"], out
    assert out["missing_ids"] == ["nope"]


def test_rows_between_two_are_chosen_before_the_cap():
    d, e, note = "did:theprotocol:eu.test:dddd", "did:theprotocol:eu.test:eeee", "A2A service payment (token=aaaaaaaa, task=n/a)"
    add = text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, fee_amount, status, "
               "transaction_type, timestamp, attached_message) VALUES (:t, :s, :r, :a, 0, CAST('completed' AS transactionstatus), "
               "'transfer', :ts, :m)")
    with engine.begin() as c:
        for i in range(fr.ROWS_BY_MESSAGE_LIMIT + 1):        # more of others' transfers under this note than one answer holds, older
            c.execute(add, {"t": f"t-f{i}", "s": C, "r": e, "a": Decimal("2"), "ts": at(10), "m": note})
        c.execute(add, {"t": "t-other-amount", "s": d, "r": e, "a": Decimal("3"), "ts": at(15), "m": note})
        c.execute(add, {"t": "t-mine", "s": d, "r": e, "a": Decimal("2"), "ts": at(20), "m": note})
    db = SessionLocal()
    try:
        every = fr.forensic_rows(fr.RowsRequest(attached_messages=[note]), True, db)
        mine = fr.forensic_rows(fr.RowsRequest(attached_messages=[note], between={"sender": d, "receiver": e, "amount": "2"}), True, db)
    finally:
        db.close()
        with engine.begin() as c:
            c.execute(text("DELETE FROM teg_transactions WHERE attached_message = :m"), {"m": note})
    assert every["messages_truncated"] is True and "t-mine" not in [r["transaction_id"] for r in every["rows"]]
    assert [r["transaction_id"] for r in mine["rows"]] == ["t-mine"] and mine["messages_truncated"] is False, mine["rows"][:3]


def test_the_journal_gives_the_balance_before_the_window_and_the_rows_inside_it():
    db = SessionLocal()
    try:
        out = fr.forensic_journal(fr.JournalRequest(accounts=[window(A, at(0), at(60)), window(C, at(0), at(60))]),
                                  True, db)
    finally:
        db.close()
    a, c = out["accounts"]
    assert Decimal(a["opening"]["liquid"]) == Decimal("95"), a
    assert [(Decimal(r["delta_liquid"]), Decimal(r["liquid"])) for r in a["rows"]] == \
        [(Decimal("-10.05"), Decimal("84.95")), (Decimal("3"), Decimal("87.95")), (Decimal("-2"), Decimal("85.95"))], a
    assert a["truncated"] is False
    assert c["opening"] is None and c["rows"] == [], c


def test_every_read_runs_in_a_read_only_transaction():
    seen = []
    db = SessionLocal()
    orig = db.execute

    def recording(stmt, *a, **k):
        seen.append(str(stmt))
        return orig(stmt, *a, **k)

    db.execute = recording
    try:
        fr.forensic_rows(fr.RowsRequest(transaction_ids=["t-1"]), True, db)
        assert seen[0] == "SET TRANSACTION READ ONLY" and seen[1].startswith("SET LOCAL statement_timeout"), seen[:2]
        fr._begin_read_only(db)
        try:
            orig(text("INSERT INTO teg_transactions (transaction_id, receiver_agent_id, amount) VALUES ('w', 'x', 1)"))
            raise AssertionError("a write inside the read-only transaction was accepted")
        except DBAPIError as e:
            assert "read-only transaction" in str(e), e
    finally:
        db.rollback()
        db.close()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM teg_transactions WHERE transaction_id = 'w'")).scalar() == 0


def test_an_account_whose_read_fails_is_named_and_the_next_still_answers():
    db = SessionLocal()
    try:
        fr._begin_read_only(db)
        bad = fr._per_account(db, lambda: db.execute(text("SELECT no_such_column FROM teg_transactions")).fetchall())
        good = fr._per_account(db, lambda: {"n": db.execute(text("SELECT count(*) FROM teg_transactions")).scalar()})
    finally:
        db.rollback()
        db.close()
    assert set(bad) == {"error"} and bad["error"] != "timeout", bad
    assert good == {"n": 8}, good


def test_a_window_is_checked_before_any_read():
    for kw in ({"since": at(10), "until": at(0)}, {"since": at(0), "until": at(0) + timedelta(days=40)}):
        try:
            fr.AccountWindow(agent_id=A, **kw)
            raise AssertionError(f"accepted {kw}")
        except ValueError:
            pass
    try:
        fr.RowsRequest()
        raise AssertionError("an empty rows request was accepted")
    except ValueError:
        pass


def test_only_this_frames_own_services_reach_the_routes():
    for path in ("/api/v1/admin/forensics/outflows", "/api/v1/admin/forensics/rows", "/api/v1/admin/forensics/journal"):
        assert ia.admin_scope_allows("own", "POST", path) is True, path
        assert ia.admin_scope_allows("peer", "POST", path) is False, path
        assert ia.admin_scope_allows("local-other", "POST", path) is False, path
        assert ("no_value", "POST", path) in set(lg.all_rows()), path


def _alembic(*args):
    from alembic import command
    from alembic.config import Config
    cfg = Config(os.path.join("/app", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join("/app", "alembic"))
    getattr(command, args[0])(cfg, *args[1:])


def _index():
    with engine.connect() as c:
        return c.execute(text("SELECT i.indisvalid, pg_get_indexdef(i.indexrelid) FROM pg_index i JOIN pg_class x "
                              "ON x.oid = i.indexrelid WHERE x.relname = 'ix_blj_agent_changed'")).first()


def test_the_migration_builds_the_index_once_and_skips_a_database_without_a_journal():
    # V0683 cut: 0013 follows 0012 (83-FE), so 0013 alone is stepped over 0012; 0012's columns stay.
    with engine.begin() as c:
        c.exec_driver_sql("DROP INDEX IF EXISTS ix_blj_agent_changed")
        c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    assert _index() is None
    _alembic("stamp", "0012_funds_hold_slash_ref")
    _alembic("upgrade", "0013_forensic_journal_index")
    valid, ddl = _index()
    assert valid is True and "(agent_id, changed_at)" in ddl, ddl
    _alembic("downgrade", "0012_funds_hold_slash_ref")
    assert _index() is None
    _alembic("upgrade", "0013_forensic_journal_index")
    _alembic("downgrade", "0012_funds_hold_slash_ref")
    _alembic("upgrade", "0013_forensic_journal_index")     # again: the index exists, IF NOT EXISTS keeps it
    assert _index()[0] is True
    with engine.begin() as c:
        c.exec_driver_sql("DROP TABLE balance_ledger_journal CASCADE")
    _alembic("downgrade", "0012_funds_hold_slash_ref")
    _alembic("upgrade", "0013_forensic_journal_index")     # no journal yet: nothing to do, no error
    assert _index() is None
    with engine.begin() as c:
        c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")


def _db_statement_timeout(value):
    """The database's own statement timeout for every NEW session (a TEG's server carries one), or its reset; the pooled
    sessions opened under it are dropped, so the tests after this one run without it."""
    with engine.begin() as c:
        db = c.exec_driver_sql("SELECT current_database()").scalar()
        c.exec_driver_sql(f'ALTER DATABASE "{db}" ' + (f"SET statement_timeout = {value}" if value else "RESET statement_timeout"))
    engine.dispose()


def _while_a_writer_holds_the_journal(seconds, step):
    """step() runs while another session holds the journal as a writer does (ROW EXCLUSIVE): a concurrent index build
    or drop waits for that session to end."""
    import threading
    import time
    held, done = threading.Event(), threading.Event()

    def writer():
        with engine.connect() as w:
            tx = w.begin()
            w.exec_driver_sql("LOCK TABLE balance_ledger_journal IN ROW EXCLUSIVE MODE")
            held.set()
            done.wait(seconds)
            tx.rollback()

    th = threading.Thread(target=writer)
    th.start()
    try:
        assert held.wait(10), "the writer never took the journal"
        t0 = time.monotonic()
        step()
        return time.monotonic() - t0
    finally:
        done.set()
        th.join(20)


def _migration_session(step):
    """0013's upgrade or downgrade run on a session of this test's own; the session's statement timeout before and after."""
    import importlib.util
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec = importlib.util.spec_from_file_location("m0013", os.path.join("/app", "alembic", "versions",
                                                                       "0013_forensic_journal_index.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with engine.connect() as conn:
        before = conn.exec_driver_sql("SHOW statement_timeout").scalar()
        conn.commit()                    # alembic owns the transaction it runs in, as at a boot
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx), ctx.begin_transaction():
            getattr(mod, step)()
        after = conn.exec_driver_sql("SHOW statement_timeout").scalar()
    return before, after


def test_the_migration_finishes_under_the_databases_statement_timeout():
    with engine.begin() as c:
        c.exec_driver_sql("DROP INDEX IF EXISTS ix_blj_agent_changed")
        c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    _alembic("stamp", "0012_funds_hold_slash_ref")
    _db_statement_timeout(300)
    try:
        waited = _while_a_writer_holds_the_journal(1.5, lambda: _alembic("upgrade", "0013_forensic_journal_index"))
        valid, ddl = _index()
        assert valid is True and "(agent_id, changed_at)" in ddl, ddl
        assert waited > 0.6, waited          # it waited for the writer, past the 300 ms the database allows a statement
        waited = _while_a_writer_holds_the_journal(1.5, lambda: _alembic("downgrade", "0012_funds_hold_slash_ref"))
        assert _index() is None
        assert waited > 0.6, waited
        for step in ("upgrade", "downgrade"):      # the session has the database's limit back for what runs after
            before, after = _migration_session(step)
            assert before == after == "300ms", (step, before, after)
        assert _index() is None
    finally:
        _db_statement_timeout(None)
        with engine.begin() as c:
            c.exec_driver_sql("DROP INDEX IF EXISTS ix_blj_agent_changed")
            c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")


def test_startup_builds_the_journal_index_only_on_an_empty_journal():
    with engine.begin() as c:
        c.exec_driver_sql("DROP TABLE IF EXISTS balance_ledger_journal CASCADE")
        c.exec_driver_sql(open(JOURNAL_SQL).read())          # a new TEG: an empty journal gets the index here
    valid, ddl = _index()
    assert valid is True and "(agent_id, changed_at)" in ddl, ddl
    with engine.begin() as c:
        c.exec_driver_sql("ALTER TABLE balance_ledger_journal DISABLE TRIGGER USER")
        c.execute(text("INSERT INTO balance_ledger_journal (agent_id, changed_at, delta_liquid, new_liquid, entry_type) "
                       "VALUES (:a, :t, 1, 1, 'transfer')"), {"a": A, "t": at(0)})
        c.exec_driver_sql("DROP INDEX ix_blj_agent_changed")
        c.exec_driver_sql(open(JOURNAL_SQL).read())          # a journal with rows: startup leaves the build to 0013
    assert _index() is None, "startup built the index on a journal with rows"


TESTS = [
    test_outflows_are_what_an_account_sent_to_another_oldest_first,
    test_outflows_name_the_cap_they_reached,
    test_rows_by_id_and_attached_message_each_once_and_the_missing_named,
    test_rows_between_two_are_chosen_before_the_cap,
    test_the_journal_gives_the_balance_before_the_window_and_the_rows_inside_it,
    test_every_read_runs_in_a_read_only_transaction,
    test_an_account_whose_read_fails_is_named_and_the_next_still_answers,
    test_a_window_is_checked_before_any_read,
    test_only_this_frames_own_services_reach_the_routes,
    test_the_migration_finishes_under_the_databases_statement_timeout,
    test_the_migration_builds_the_index_once_and_skips_a_database_without_a_journal,
    test_startup_builds_the_journal_index_only_on_an_empty_journal,
]


def _alarm(signum, frame):
    raise TimeoutError("test took longer than 60 s")


def _cleanup():
    try:
        with engine.begin() as c:
            c.exec_driver_sql("DROP TABLE IF EXISTS balance_ledger_journal CASCADE")
            c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
        Base.metadata.drop_all(engine)
    except Exception as e:  # noqa: BLE001
        print(f"cleanup: {type(e).__name__}: {str(e)[:160]}")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    try:
        seed()
        for t in TESTS:
            signal.alarm(60)
            try:
                t()
                print(f"PASS  {t.__name__}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                import traceback
                print(f"FAIL  {t.__name__}: {e}")
                traceback.print_exc()
            finally:
                signal.alarm(0)
    finally:
        _cleanup()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
