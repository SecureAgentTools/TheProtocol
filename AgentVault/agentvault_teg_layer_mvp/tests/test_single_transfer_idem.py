"""§POCKETBRIDGE5 W-F — the three single-transfer treasury siblings' idempotency windows.

Integration test (real Postgres, real endpoint code) for treasury_transfer /
treasury_receive / fee_collector_distribute in endpoints_treasury.py. Runs
against a THROWAWAY database (DATABASE_URL) — never a production schema.
Harness: scratchpad/test_singleidem_harness.sh (clone of test_idemfix_harness.sh).

THE TWO WINDOWS (pre-fix), same class §IDEMFIX closed on reward_fund 2026-08-12:

  WINDOW A (double-pay): execute_transfer commits the money INTERNALLY, but
  `_moved` flipped only after the cosmetic label commit. A throw in that gap hit
  `if not _moved: _idem_fail` → the key was marked FAILED → check_and_create
  DELETES failed records and re-runs → a same-key retry RE-PAID.

  WINDOW B (stuck pending): a throw after `_moved=True` (balance reads, logging,
  response build) skipped both _idem_fail and _idem_complete → the key stayed
  `pending` → every same-key retry 409'd for the 24h TTL.

THE FIX: `_moved` flips the instant execute_transfer returns; the label commit is
best-effort; every post-money throw caches the COMPLETED response via
`_idem_cache_single` so a same-key retry REPLAYS it. Δ-irrelevant — pure
idempotency-record state, the money legs are untouched.

Mutation-verify: against the PRE-fix endpoints_treasury.py, scenario B fails with
a DOUBLE PAY and scenario C fails with a 409 retry. Runner exits non-zero on any
failure — a suite that cannot fail measures nothing.

V0686 86-DS, treasury_receive (scenarios D to K): a caller that lost the answer of a
deposit looks it up by its reference, and reads a 4xx as "nothing was taken". So the
transaction row carries its type and its reference from its creation, before the units
move, and once they have moved the answer is the finished booking, or a 500 when that
cannot be read, never a 4xx. Against the code before it D, E, F, G and K fail.

Run:  python tests/test_single_transfer_idem.py   (inside a container with TEG deps)
"""
import os
import sys
import asyncio
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine
from sqlalchemy.orm import close_all_sessions, sessionmaker

from src.teg_core_service.database.models import (
    Base, AgentTEGProfile, SystemConfig, TEGTransaction,
)
import src.teg_core_service.api.v1.endpoints_treasury as ep
from src.teg_core_service.core.idempotency import IdempotencyRecord
from src.teg_core_service.core.error_handling import TEGException

TREASURY = "did:theprotocol:teg_system_treasury"
FEECOLL = "teg:system:fee_collector"
TARGET = "did:theprotocol:singleidem-target"

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
# the sync driver NAMED (psycopg2), as the TEG names it (§DEPS sqla-driver-pin)
from src.teg_core_service.core.db_url import sync_engine_url  # noqa: E402
DB_URL = sync_engine_url(_raw)
engine = create_engine(DB_URL)
SessionLocal = sessionmaker(bind=engine)


async def _noop_async(*a, **k):
    return True

ep._emit_treasury_transfer_event = _noop_async
try:
    import src.teg_core_service.transfer_service_enhanced as tse
    tse._emit_transfer_event = _noop_async
except Exception:
    pass


def reset_db():
    close_all_sessions()   # one a failed scenario left open holds its rows, and the drop would wait for them
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


def seed(db):
    for aid, b in [(FEECOLL, 1000), (TREASURY, 1000), (TARGET, 100)]:
        db.add(AgentTEGProfile(
            agent_id=aid, token_balance=Decimal(str(b)), audited_balance=Decimal(str(b)),
            locked_balance=Decimal("0"), wrapped_balance=Decimal("0"),
            reputation_score=0, account_status="active",
        ))
    db.add(SystemConfig(key="treasury_did", value=TREASURY))
    db.add(SystemConfig(key="fee_collection_address", value=FEECOLL))
    db.commit()


def bal(db, aid):
    row = db.query(AgentTEGProfile).filter_by(agent_id=aid).one()
    db.refresh(row)
    return row.token_balance


def idem_status(db, key):
    row = db.query(IdempotencyRecord).filter_by(idempotency_key=key).one_or_none()
    return row.status if row else None


class Req:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def rows(db, ref="ref:ref-si"):
    """The transaction rows under one message, as another session reads them."""
    with SessionLocal() as other:
        return [(r.transaction_type, r.attached_message, r.status.value, r.amount)
                for r in other.query(TEGTransaction).filter_by(attached_message=ref)]


def t_req(amount="25"):
    return Req(target_agent_id=TARGET, amount=Decimal(amount), reason="singleidem_test", reference_id="ref-si")


def r_req(amount="25"):
    # TreasuryReceiveRequest's fields; V0682 82-FH added funds_hold_escalation_id (None unless a slash drains a held account),
    # V0683 83-FE funds_hold_slash_ref (the slash such a drain belongs to)
    return Req(source_agent_id=TARGET, amount=Decimal(amount), reason="singleidem_test", reference_id="ref-si",
               funds_hold_escalation_id=None, funds_hold_slash_ref=None, returns_stage=False)


_LOOP = None


def run(coro):
    """Every scenario's coroutines on ONE private event loop, as asyncio.get_event_loop() gave them until Python 3.14,
    which no longer makes a loop for a thread that has none (it raises "There is no current event loop")."""
    global _LOOP
    if _LOOP is None or _LOOP.is_closed():
        _LOOP = asyncio.new_event_loop()
    return _LOOP.run_until_complete(coro)


# ── Scenario A: happy path + same-key replay moves money ONCE ────────────────
def test_a_happy_and_replay():
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)
    r1 = run(ep.treasury_transfer(request=t_req(), is_admin=True, db=db, idempotency_key="si-a"))
    assert str(r1.status) == "completed", f"first call not completed: {r1.status}"
    after1 = bal(db, TARGET)
    assert after1 - before == Decimal("25"), f"paid {after1 - before}, want 25"
    r2 = run(ep.treasury_transfer(request=t_req(), is_admin=True, db=db, idempotency_key="si-a"))
    assert r2.transaction_id == r1.transaction_id, "replay must return the SAME transaction"
    assert bal(db, TARGET) == after1, "replay moved money"
    db.close()


# ── Scenario B: WINDOW A — throw at the label commit must not enable a re-pay ─
def test_b_label_commit_throw_never_double_pays():
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)

    real_execute = ep.TransferService.execute_transfer
    real_commit = db.commit
    state = {"armed": False, "thrown": False}

    def wrapped_execute(*a, **k):
        tx = real_execute(*a, **k)
        state["armed"] = True          # the NEXT commit is the label commit
        return tx

    def wrapped_commit(*a, **k):
        if state["armed"] and not state["thrown"]:
            state["thrown"] = True
            state["armed"] = False
            raise RuntimeError("injected: label-commit failure (Window A)")
        return real_commit(*a, **k)

    ep.TransferService.execute_transfer = staticmethod(wrapped_execute)
    db.commit = wrapped_commit
    try:
        try:
            r1 = run(ep.treasury_transfer(request=t_req(), is_admin=True, db=db, idempotency_key="si-b"))
            first_tx = r1.transaction_id           # fixed code: succeeds despite the label failure
        except TEGException:
            first_tx = None                        # pre-fix code: the request 400s
        assert state["thrown"], "the injection never fired — the scenario measured nothing"
        paid1 = bal(db, TARGET) - before
        assert paid1 == Decimal("25"), f"after call 1 paid {paid1}, want exactly 25"

        # Same-key retry. Pre-fix: the key was marked FAILED → deleted → RE-PAID.
        r2 = run(ep.treasury_transfer(request=t_req(), is_admin=True, db=db, idempotency_key="si-b"))
        paid2 = bal(db, TARGET) - before
        assert paid2 == Decimal("25"), f"DOUBLE PAY: after retry paid {paid2}, want exactly 25"
        if first_tx is not None:
            assert r2.transaction_id == first_tx, "retry must replay the same transaction"
    finally:
        ep.TransferService.execute_transfer = real_execute
        db.commit = real_commit
        db.close()


# ── Scenario C: WINDOW B — post-money throw must cache COMPLETED, not pending ─
def test_c_postmoney_throw_caches_completed():
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)

    real_logtx = ep.log_transaction

    def boom(*a, **k):
        raise RuntimeError("injected: post-money step failure (Window B)")

    ep.log_transaction = boom
    try:
        try:
            run(ep.treasury_transfer(request=t_req(), is_admin=True, db=db, idempotency_key="si-c"))
            raised = False
        except TEGException:
            raised = True
        assert raised, "the injection never surfaced — the scenario measured nothing"
        assert bal(db, TARGET) - before == Decimal("25"), "the money leg must be durable"
        st = idem_status(db, "si-c")
        assert st == "completed", f"record is {st!r}, want completed (pre-fix: pending → 24h of 409s)"
    finally:
        ep.log_transaction = real_logtx

    # retry with logging healthy again: replays, never re-pays, never 409s
    r2 = run(ep.treasury_transfer(request=t_req(), is_admin=True, db=db, idempotency_key="si-c"))
    assert str(r2.status) == "completed"
    assert bal(db, TARGET) - before == Decimal("25"), "retry moved money"
    db.close()


# ── Scenario D: WINDOW B on treasury_receive (the reverse direction) ─────────
def test_d_receive_postmoney_throw():
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)

    real_logtx = ep.log_transaction

    def boom(*a, **k):
        raise RuntimeError("injected: post-money step failure (receive)")

    ep.log_transaction = boom
    try:
        r1 = run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-d"))
        assert (str(r1.status), r1.new_source_balance) == ("completed", Decimal("75")), f"not the finished booking: {r1}"
        assert before - bal(db, TARGET) == Decimal("25"), "the clawback leg must be durable"
        st = idem_status(db, "si-d")
        assert st == "completed", f"record is {st!r}, want completed"
    finally:
        ep.log_transaction = real_logtx
    r2 = run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-d"))
    assert str(r2.status) == "completed" and r2.transaction_id == r1.transaction_id
    assert before - bal(db, TARGET) == Decimal("25"), "retry moved money"
    db.close()


DEPOSIT = ("treasury_singleidem_test", "ref:ref-si", "completed", Decimal("25"))


# ── Scenario E: no commit after the booking lands: the row is labeled already ─
def test_e_receive_row_is_labeled_before_the_units_move():
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)
    real_execute, real_commit = ep.TransferService.execute_transfer, db.commit
    state = {"booked": False, "thrown": 0}

    def wrapped_execute(*a, **k):
        tx = real_execute(*a, **k)
        state["booked"] = True
        return tx

    def wrapped_commit(*a, **k):
        if state["booked"]:
            state["thrown"] += 1
            raise RuntimeError("injected: the service stopped after the booking")
        return real_commit(*a, **k)

    ep.TransferService.execute_transfer = staticmethod(wrapped_execute)
    db.commit = wrapped_commit
    try:
        run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-e"))
    finally:
        ep.TransferService.execute_transfer = staticmethod(real_execute)
        db.commit = real_commit
        db.rollback()
    assert state["thrown"], "the injection never fired — the scenario measured nothing"
    assert before - bal(db, TARGET) == Decimal("25"), "the units moved once"
    assert rows(db) == [DEPOSIT], f"the booked row under its reference: {rows(db)}"
    db.close()


# ── Scenario F: a read after the booking fails once: the finished booking ────
def test_f_receive_read_after_the_booking_fails_once():
    """Whatever the failed read raised: an error of its own, the ledger's, or the database's (which then refuses every
    statement until the transaction is rolled back)."""
    from sqlalchemy import text
    real_balance = ep.AgentCRUD.get_balance

    def plain_error(_db):
        raise RuntimeError("injected: the balance could not be read")

    def ledger_error(_db):
        raise TEGException(status_code=404, error_code=ep.ErrorCode.VALIDATION_INVALID_INPUT,
                           message="injected: the balance could not be read")

    def database_error(_db):
        _db.execute(text("SELECT 1/0"))

    for fail in (plain_error, ledger_error, database_error):
        reset_db()
        db = SessionLocal(); seed(db)
        before = bal(db, TARGET)
        key = f"si-f-{fail.__name__}"
        state = {"left": 1}

        def flaky(_db, *a, **k):
            if state["left"]:
                state["left"] -= 1
                fail(_db)
            return real_balance(_db, *a, **k)

        ep.AgentCRUD.get_balance = staticmethod(flaky)
        try:
            r1 = run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key=key))
        finally:
            ep.AgentCRUD.get_balance = staticmethod(real_balance)
        assert state["left"] == 0, "the injection never fired — the scenario measured nothing"
        assert (r1.status, r1.reference_id, r1.amount, r1.new_source_balance, r1.new_treasury_balance) == (
            "completed", "ref-si", Decimal("25"), Decimal("75"), Decimal("1025")), f"{fail.__name__}: not the finished booking: {r1}"
        assert idem_status(db, key) == "completed", fail.__name__
        r2 = run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key=key))
        assert r2.transaction_id == r1.transaction_id, f"{fail.__name__}: the retry answers the same booking"
        assert before - bal(db, TARGET) == Decimal("25"), f"{fail.__name__}: the units moved once"
        db.close()


# ── Scenario G: the booking cannot be read at all: a 500, never a 4xx ────────
def test_g_receive_booking_cannot_be_read():
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)
    real_balance = ep.AgentCRUD.get_balance

    def broken(*a, **k):
        raise ValueError("injected: the balance could not be read")

    ep.AgentCRUD.get_balance = staticmethod(broken)
    try:
        run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-g"))
        status = 200
    except TEGException as e:
        status = e.status_code
        said = str(e.detail)
    finally:
        ep.AgentCRUD.get_balance = staticmethod(real_balance)
    assert status == 500, f"answered {status}: a caller reads a 4xx as 'nothing was taken'"
    assert "The units moved" in said, said
    assert before - bal(db, TARGET) == Decimal("25") and rows(db) == [DEPOSIT]
    try:
        run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-g"))
        again = 200
    except TEGException as e:
        again = e.status_code
    assert again == 409, f"the same key answered {again}"
    assert before - bal(db, TARGET) == Decimal("25"), "the retry moved money"
    db.close()


# ── Scenario H: a deposit refused in the transfer itself stays a 400 ─────────
def test_h_receive_refused_in_the_transfer():
    reset_db()
    db = SessionLocal(); seed(db)
    real_execute = ep.TransferService.execute_transfer

    def drained(*a, **k):
        with SessionLocal() as other:      # the source's units left between the route's check and the transfer
            other.query(AgentTEGProfile).filter_by(agent_id=TARGET).update(
                {"token_balance": Decimal("5"), "audited_balance": Decimal("5")})
            other.commit()
        return real_execute(*a, **k)

    ep.TransferService.execute_transfer = staticmethod(drained)
    try:
        run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-h"))
        status = 200
    except TEGException as e:
        status = e.status_code
    finally:
        ep.TransferService.execute_transfer = staticmethod(real_execute)
    assert status == 400, f"answered {status}"
    assert bal(db, TARGET) == Decimal("5") and bal(db, TREASURY) == Decimal("1000"), "a refused deposit moved units"
    assert not [r for r in rows(db) if r[2] == "completed"], "a refused deposit reads as booked"
    assert idem_status(db, "si-h") == "failed", "the key is free for a retry"
    db.close()


# ── Scenario I: the service a booted TEG uses hands the type on ──────────────
def test_i_receive_through_the_booted_service():
    reset_db()
    db = SessionLocal(); seed(db)
    real_service = ep.TransferService
    ep.TransferService = tse.EnhancedTransferService
    try:
        r1 = run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-i"))
    finally:
        ep.TransferService = real_service
    assert str(r1.status) == "completed" and bal(db, TARGET) == Decimal("75")
    assert rows(db) == [DEPOSIT], f"the booked row under its reference: {rows(db)}"
    db.close()


# ── Scenario J: a normal run, with a reference and without one (a control) ───
def test_j_receive_normal_run():
    reset_db()
    db = SessionLocal(); seed(db)
    r1 = run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-j"))
    assert (r1.status, r1.amount, r1.reason, r1.reference_id, r1.new_source_balance, r1.new_treasury_balance, r1.source_agent_id,
            r1.treasury_did) == ("completed", Decimal("25"), "singleidem_test", "ref-si", Decimal("75"), Decimal("1025"), TARGET, TREASURY)
    assert rows(db) == [DEPOSIT]
    bare = r_req("5"); bare.reference_id = None
    assert run(ep.treasury_receive(request=bare, is_admin=True, db=db, idempotency_key="si-j2")).status == "completed"
    assert bal(db, TARGET) == Decimal("70"), "each deposit moved its units once"
    assert [r[0] for r in rows(db, None)] == ["treasury_singleidem_test"], "without a reference the row has its type and no message"
    db.close()


# ── Scenario K: a reference longer than the column never stops a deposit ─────
def test_k_receive_reference_longer_than_the_column():
    reset_db()
    db = SessionLocal(); seed(db)
    req = r_req(); req.reference_id = "x" * 400
    r1 = run(ep.treasury_receive(request=req, is_admin=True, db=db, idempotency_key="si-k"))
    assert r1.status == "completed" and r1.reference_id == "x" * 400 and bal(db, TARGET) == Decimal("75")
    kept = ("ref:" + "x" * 400)[:256]
    assert rows(db, kept) == [("treasury_singleidem_test", kept, "completed", Decimal("25"))], "the row carries the head of it"
    db.close()


TESTS = [
    test_a_happy_and_replay,
    test_b_label_commit_throw_never_double_pays,
    test_c_postmoney_throw_caches_completed,
    test_d_receive_postmoney_throw,
    test_e_receive_row_is_labeled_before_the_units_move,
    test_f_receive_read_after_the_booking_fails_once,
    test_g_receive_booking_cannot_be_read,
    test_h_receive_refused_in_the_transfer,
    test_i_receive_through_the_booted_service,
    test_j_receive_normal_run,
    test_k_receive_reference_longer_than_the_column,
]

if __name__ == "__main__":
    # Per-scenario ALARM: the pre-fix code can HANG scenario B (the aborted
    # label-commit transaction keeps its connection wedged and a later
    # statement blocks forever). A mutation run must FAIL legibly, not hang
    # the harness — 60s per scenario is 20x the healthy runtime.
    import signal

    def _alarm(signum, frame):
        raise TimeoutError("scenario exceeded 60s — a hang IS the failure")

    signal.signal(signal.SIGALRM, _alarm)
    failed = 0
    for t in TESTS:
        signal.alarm(60)
        try:
            t()
            print(f"PASS  {t.__name__}", flush=True)
        except AssertionError as e:
            failed += 1
            print(f"FAIL  {t.__name__} — {e}", flush=True)
        except Exception as e:
            failed += 1
            print(f"ERROR {t.__name__} — {type(e).__name__}: {e}", flush=True)
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed", flush=True)
    sys.exit(1 if failed else 0)
