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
`_idem_cache_single` (V0692: `_booked_answer`) so a same-key retry REPLAYS it. Δ-irrelevant — pure
idempotency-record state, the money legs are untouched.

Mutation-verify: against the PRE-fix endpoints_treasury.py, scenario B fails with
a DOUBLE PAY and scenario C fails with a 409 retry. Runner exits non-zero on any
failure — a suite that cannot fail measures nothing.

V0686 86-DS, treasury_receive (scenarios D to K): a caller that lost the answer of a
deposit looks it up by its reference, and reads a 4xx as "nothing was taken". So the
transaction row carries its type and its reference from its creation, before the units
move, and once they have moved the answer is the finished booking, or a 500 when that
cannot be read, never a 4xx (V0692: the same key finds it later). Against the code before it D, E, F, G and K fail.

V0692 92-CN point 13 (scenarios L to S): treasury/transfer and fee-collector/distribute answer a booking as a booking when a
later step fails, and a COMMIT whose answer is lost and whose row cannot be read is "not known" (503), never a refusal: the
key's record stays, and the same key finds the booking. Against the code before it C, G, L, M, N, O, R and S fail.

Run:  python tests/test_single_transfer_idem.py   (inside a container with TEG deps)
"""
import os
import sys
import json
import asyncio
from datetime import timedelta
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
import src.teg_core_service.api.v1.endpoints_token as tok
from src.teg_core_service.api.v1.schemas import TokenTransferRequest
from src.teg_core_service.database import crud
from src.teg_core_service.database.models import TransactionStatus
from src.teg_core_service.core.idempotency import IdempotencyRecord, IdempotencyService
from src.teg_core_service.core.error_handling import ErrorCode, TEGException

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
        fired = []
        ep.log_transaction = lambda *a, **k: (fired.append(1), boom())
        r1 = run(ep.treasury_transfer(request=t_req(), is_admin=True, db=db, idempotency_key="si-c"))
        assert fired, "the injection never fired — the scenario measured nothing"
        assert str(r1.status) == "completed", f"a booked move was answered {r1}"   # 92-CN point 13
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
    # 92-CN point 13: the balances can be read again, and the same key finds the booking
    again = run(ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key="si-g"))
    assert str(again.status) == "completed" and idem_status(db, "si-g") == "completed", again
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


# ── V0692 92-CN point 13 ─────────────────────────────────────────────────────
def answered(coro):
    """The route's answer, or the status it refused with."""
    try:
        return run(coro)
    except Exception as e:
        return getattr(e, "status_code", None) or repr(e)


def d_req(amount="25"):
    return Req(target_agent_id=TARGET, amount=Decimal(amount), reason="singleidem_test", reference_id="ref-si")


# (name, the call, what the units did to TARGET's balance)
SINGLE_MOVES = [
    ("treasury_transfer", lambda db, key: ep.treasury_transfer(request=t_req(), is_admin=True, db=db, idempotency_key=key), 25),
    ("treasury_receive", lambda db, key: ep.treasury_receive(request=r_req(), is_admin=True, db=db, idempotency_key=key), -25),
    ("fee_collector_distribute",
     lambda db, key: ep.fee_collector_distribute(request=d_req(), is_admin=True, db=db, idempotency_key=key), 25),
]


def _balance_read_fails_once(name, call, moved, key):
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)
    real_balance = ep.AgentCRUD.get_balance
    state = {"left": 1}

    def flaky(_db, *a, **k):
        if state["left"]:
            state["left"] -= 1
            raise RuntimeError("injected: the balance could not be read")
        return real_balance(_db, *a, **k)

    ep.AgentCRUD.get_balance = staticmethod(flaky)
    try:
        r1 = answered(call(db, key))
    finally:
        ep.AgentCRUD.get_balance = staticmethod(real_balance)
    assert state["left"] == 0, f"{name}: the injection never fired"
    assert getattr(r1, "status", None) == "completed", f"{name}: a booked move was answered {r1}"
    assert idem_status(db, key) == "completed", name
    r2 = answered(call(db, key))
    assert getattr(r2, "transaction_id", r2) == r1.transaction_id, f"{name}: the retry answers {r2}"
    assert bal(db, TARGET) - before == Decimal(moved), f"{name}: the units moved once"
    db.close()


def test_l_transfer_read_after_the_booking_fails_once():
    _balance_read_fails_once(*SINGLE_MOVES[0], "si-l")


def test_m_distribute_read_after_the_booking_fails_once():
    _balance_read_fails_once(*SINGLE_MOVES[2], "si-m")


def lose_the_commit(db, done=True, unread=True, after=0):
    """A booking's COMMIT (the one after `after` earlier ones): done or never run, its answer lost, and with `unread` the
    row cannot be read afterwards. Returns (what happened, the call that puts everything back)."""
    real_commit, real_update = db.commit, crud.TransactionCRUD.update_status
    state = {"fired": False, "seen": 0}

    def completed(session):
        return session.query(TEGTransaction).filter(TEGTransaction.status == TransactionStatus.COMPLETED).count()

    def commit():
        with SessionLocal() as other:
            books = not state["fired"] and completed(db) > completed(other)
        state["seen"] += books
        if not books or state["seen"] <= after:
            return real_commit()
        state["fired"] = True
        if done:
            real_commit()
        else:
            db.info.get("move_id_commit_sent", []).append(True)   # it went out and never ran
        raise RuntimeError("injected: the answer of the COMMIT was lost")

    def update(*a, **k):
        if state["fired"] and unread:
            raise RuntimeError("injected: the database is gone")
        return real_update(*a, **k)

    db.commit = commit
    crud.TransactionCRUD.update_status = staticmethod(update)

    def restore():
        del db.commit
        crud.TransactionCRUD.update_status = staticmethod(real_update)

    return state, restore


def lost(call, db, key, **how):
    state, restore = lose_the_commit(db, **how)
    try:
        r = answered(call(db, key))
    finally:
        restore()
    assert state["fired"], "the injection never fired — the scenario measured nothing"
    return r


def test_n_a_lost_commit_is_not_known_and_the_key_finds_it():
    for name, call, moved in SINGLE_MOVES:
        reset_db()
        db = SessionLocal(); seed(db)
        before, key = bal(db, TARGET), f"si-n-{name}"
        r1 = lost(call, db, key)
        assert r1 == 503, f"{name}: a booked move whose answer was lost was answered {r1}"
        db.close()
        db = SessionLocal()
        assert idem_status(db, key) == "pending", f"{name}: the key's record stays: {idem_status(db, key)}"
        r2 = answered(call(db, key))
        assert getattr(r2, "status", None) == "completed", f"{name}: the same key answers the booking, not {r2}"
        assert idem_status(db, key) == "completed", name
        assert bal(db, TARGET) - before == Decimal(moved), f"{name}: the units moved once"
        db.close()


def test_o_a_commit_that_never_ran_and_cannot_be_read():
    for name, call, _moved_by in SINGLE_MOVES:
        reset_db()
        db = SessionLocal(); seed(db)
        before, key = bal(db, TARGET), f"si-o-{name}"
        r1 = lost(call, db, key, done=False)
        assert r1 == 503, f"{name}: not known, not {r1}"
        db.close()
        db = SessionLocal()
        r2 = answered(call(db, key))
        assert r2 == 409, f"{name}: a key that booked nothing answers no booking: {r2}"
        assert bal(db, TARGET) == before, f"{name}: nothing moved"
        db.close()


def test_p_a_commit_that_never_ran_and_can_be_read_stays_a_refusal():
    for name, call, _moved_by in SINGLE_MOVES:
        reset_db()
        db = SessionLocal(); seed(db)
        before, key = bal(db, TARGET), f"si-p-{name}"
        r1 = lost(call, db, key, done=False, unread=False)
        assert r1 == 400, f"{name}: the row says nothing moved: {r1}"
        assert bal(db, TARGET) == before and idem_status(db, key) == "failed", name
        db.close()


def test_q_an_earlier_commit_says_nothing_about_the_next_move():
    reset_db()
    db = SessionLocal(); seed(db)
    name, call, _moved_by = SINGLE_MOVES[0]
    assert answered(call(db, "si-q-1")).status == "completed"
    before = bal(db, TARGET)
    real_locks, real_update = crud.lock_profiles, crud.TransactionCRUD.update_status

    def broken(*a, **k):
        raise RuntimeError("injected: before any COMMIT")

    crud.lock_profiles = broken
    crud.TransactionCRUD.update_status = staticmethod(broken)
    try:
        r = answered(call(db, "si-q-2"))
    finally:
        crud.lock_profiles = real_locks
        crud.TransactionCRUD.update_status = staticmethod(real_update)
    assert r == 400, f"no COMMIT of this move was sent: {r}"
    assert bal(db, TARGET) == before
    db.close()


def test_r_a_waterfall_leg_whose_answer_is_lost():
    call = lambda db, key: ep.reward_fund(request=ep.RewardFundRequest(
        target_agent_id=TARGET, amount=Decimal("25"), reason="singleidem_test", reference_id="ref-si"),
        is_admin=True, db=db, idempotency_key=key)
    for done in (True, False):
        reset_db()
        db = SessionLocal(); seed(db)
        first = db.query(AgentTEGProfile).filter_by(agent_id=FEECOLL).one()
        first.token_balance = first.audited_balance = Decimal("10")   # 10 from the fee collector, 15 from the treasury
        db.commit()
        before, key = bal(db, TARGET), f"si-r-{done}"
        r1 = lost(call, db, key, done=done, after=1)
        assert r1 == 503, f"done={done}: no partial answer while a leg is not known: {r1}"
        db.close()
        db = SessionLocal()
        assert idem_status(db, key) == "pending", idem_status(db, key)
        r2 = answered(call(db, key))
        if done:
            assert (r2.status, r2.funded_amount, [leg["amount"] for leg in r2.legs], [leg["source"] for leg in r2.legs]) == (
                "completed", Decimal("25"), ["10.000000000000000000", "15.000000000000000000"],
                ["fee_collector", "treasury"]), r2
            assert bal(db, TARGET) - before == Decimal("25")
        else:
            assert r2 == 409, f"ten of 25 are booked: no answer for the whole: {r2}"
            assert bal(db, TARGET) - before == Decimal("10")
        db.close()


def test_s_the_agents_own_transfer():
    other = "did:theprotocol:singleidem-other"
    call = lambda db, key: tok.transfer_tokens(
        request=TokenTransferRequest(receiver_agent_id=other, amount=Decimal("5"), fee_amount=Decimal("0")),
        sender_id=TARGET, idempotency_key=key, db=db)
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)
    r1 = lost(call, db, "si-s")
    assert r1 == 503, f"a booked transfer whose answer was lost was answered {r1}"
    db.close()
    db = SessionLocal()
    r2 = answered(call(db, "si-s"))
    assert getattr(r2, "status", None) == "completed", f"the same key answers the booking, not {r2}"
    assert before - bal(db, TARGET) == Decimal("5"), "the units moved once"
    db.close()


def reward(amount="25"):
    return lambda db, key: ep.reward_fund(request=ep.RewardFundRequest(
        target_agent_id=TARGET, amount=Decimal(amount), reason="singleidem_test", reference_id="ref-si"),
        is_admin=True, db=db, idempotency_key=key)


def said(value):
    """A funding's answer as (status, funded, the legs' amounts), or the refusal's status code."""
    if isinstance(value, int):
        return value
    body = json.loads(value.body) if hasattr(value, "body") else value.model_dump(mode="json")
    if "funded_amount" not in body:
        return value.status_code
    return (body["status"], Decimal(body["funded_amount"]), [Decimal(leg["amount"]) for leg in body["legs"]])


def two_legs(db):
    """10 from the fee collector, the rest from the treasury."""
    first = db.query(AgentTEGProfile).filter_by(agent_id=FEECOLL).one()
    first.token_balance = first.audited_balance = Decimal("10")
    db.commit()


def a_day_passes(key):
    """Everything the key's record says about time moves 25 hours back."""
    with SessionLocal() as other:
        r = other.query(IdempotencyRecord).filter_by(idempotency_key=key).one()
        r.created_at -= timedelta(hours=25)
        r.expires_at -= timedelta(hours=25)
        if r.completed_at:
            r.completed_at -= timedelta(hours=25)
        other.commit()


# 92-CN, after the independent read: what is booked is a fact of the key
def test_t_a_funding_whose_read_fails_after_a_booked_leg():
    whole = ("completed", Decimal("25"), [Decimal("25")])
    part = ("exhausted", Decimal("10"), [Decimal("10")])
    both = ("completed", Decimal("25"), [Decimal("10"), Decimal("15")])
    for name, legs, failing, want, moved in (("one leg", 1, 1, whole, 25), ("the first of two", 2, 1, part, 10),
                                             ("the last read", 2, 3, both, 25)):
        reset_db()
        db = SessionLocal(); seed(db)
        if legs == 2:
            two_legs(db)
        before, key = bal(db, TARGET), f"si-t-{legs}-{failing}"
        real_balance = ep.AgentCRUD.get_balance
        state = {"calls": 0}

        def flaky(_db, *a, **k):
            state["calls"] += 1
            if state["calls"] == failing:
                raise RuntimeError("injected: the balance could not be read")
            return real_balance(_db, *a, **k)

        ep.AgentCRUD.get_balance = staticmethod(flaky)
        try:
            r1 = said(answered(reward()(db, key)))
        finally:
            ep.AgentCRUD.get_balance = staticmethod(real_balance)
        assert state["calls"] >= failing, f"{name}: the injection never fired"
        assert r1 == want, f"{name}: answered {r1}, booked {want}"
        r2 = said(answered(reward()(db, key)))
        assert r2 == want, f"{name}: the same key answers {r2}"
        assert bal(db, TARGET) - before == Decimal(moved), f"{name}: moved {bal(db, TARGET) - before}"
        db.close()
        a_day_passes(key)
        db = SessionLocal()
        if want[1] < 25:   # a part: the key never pays the whole again
            r3 = said(answered(reward()(db, key)))
            assert r3 == want and bal(db, TARGET) - before == Decimal(moved), f"{name}: a day later {r3}"
        db.close()


def test_u_a_repeat_that_cannot_look_the_key_up():
    name, call, moved = SINGLE_MOVES[1]
    reset_db()
    db = SessionLocal(); seed(db)
    before, key = bal(db, TARGET), "si-u"
    assert lost(call, db, key) == 503
    db.close()

    small = create_engine(DB_URL, pool_size=1, max_overflow=0, pool_timeout=0.3)
    held = small.connect()
    try:
        db = sessionmaker(bind=small)()
        r = answered(call(db, key))
        db.close()
    finally:
        held.close()
        small.dispose()
    assert r == 503, f"a repeat whose lookup got no connection was answered {r}"
    db = SessionLocal()
    assert idem_status(db, key) == "pending", f"the record stays: {idem_status(db, key)}"

    real_balance = ep.AgentCRUD.get_balance

    def broken(*a, **k):
        raise RuntimeError("injected: the balance could not be read")

    ep.AgentCRUD.get_balance = staticmethod(broken)
    try:
        r = answered(call(db, key))
    finally:
        ep.AgentCRUD.get_balance = staticmethod(real_balance)
    assert r == 503, f"a repeat whose answer cannot be read was answered {r}"
    db.close()

    db = SessionLocal()
    IdempotencyService.mark_failed(db, key, {"error": "a second request gave up"})
    assert idem_status(db, key) == "pending", "a record that names a booking was marked failed"
    assert getattr(answered(call(db, key)), "status", None) == "completed"
    assert abs(bal(db, TARGET) - before) == Decimal("25"), "the units moved once"
    db.close()


def test_v_a_half_paid_key_after_a_day():
    reset_db()
    db = SessionLocal(); seed(db); two_legs(db)
    before, key = bal(db, TARGET), "si-v"
    assert lost(reward(), db, key, done=False, after=1) == 503
    db.close()
    db = SessionLocal()
    assert said(answered(reward()(db, key))) == 409, "young: the second leg may still be running"
    db.close()
    a_day_passes(key)
    db = SessionLocal()
    r = said(answered(reward()(db, key)))
    assert r == ("exhausted", Decimal("10"), [Decimal("10")]), f"a day later the booked part is answered, not {r}"
    assert bal(db, TARGET) - before == Decimal("10"), f"paid {bal(db, TARGET) - before}"
    db.close()
    a_day_passes(key)
    db = SessionLocal()
    IdempotencyService.cleanup_expired(db)
    assert said(answered(reward()(db, key))) == r and bal(db, TARGET) - before == Decimal("10")
    # a leg of the old request that arrives now books nothing
    try:
        crud.TransferService.execute_transfer(db, TREASURY, TARGET, Decimal("15"), fee_amount=Decimal("0"), booked_for=key)
        raise AssertionError("a leg was booked under a key that had been answered")
    except TEGException as e:
        assert e.status_code == 409, e.status_code
    db.rollback()
    assert bal(db, TARGET) - before == Decimal("10")
    db.close()

    # one booking, unanswered: a day later it is answered, never made again
    name, call, moved = SINGLE_MOVES[1]
    reset_db()
    db = SessionLocal(); seed(db)
    before = bal(db, TARGET)
    assert lost(call, db, "si-v-one") == 503
    db.close()
    a_day_passes("si-v-one")
    db = SessionLocal()
    IdempotencyService.cleanup_expired(db)
    assert getattr(answered(call(db, "si-v-one")), "status", None) == "completed"
    assert abs(bal(db, TARGET) - before) == Decimal("25"), "booked once"
    db.close()


def test_w_a_treasury_row_is_labeled_before_the_units_move():
    for name, call, _moved_by in (SINGLE_MOVES[0], SINGLE_MOVES[2]):
        reset_db()
        db = SessionLocal(); seed(db)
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
            answered(call(db, f"si-w-{name}"))
        finally:
            ep.TransferService.execute_transfer = staticmethod(real_execute)
            db.commit = real_commit
            db.rollback()
        assert state["booked"], f"{name}: nothing was booked"
        kind = {"treasury_transfer": "treasury_singleidem_test", "fee_collector_distribute": "fee_distribute_singleidem_test"}[name]
        assert rows(db) == [(kind, "ref:ref-si", "completed", Decimal("25"))], f"{name}: rows {rows(db)}"
        db.close()


def test_x_a_booking_finished_between_the_claim_and_the_lookup():
    name, call, moved = SINGLE_MOVES[1]
    reset_db()
    db = SessionLocal(); seed(db)
    before, key = bal(db, TARGET), "si-x"
    assert getattr(answered(call(db, key)), "status", None) == "completed"
    db.close()

    # the repeat's claim still sees the record pending; by the time the row is read the first call has finished it
    real = ep.IdempotencyService.__dict__["check_and_create"]

    def still_pending(*a, **k):
        raise TEGException(status_code=409, error_code=ErrorCode.IDEM_DUPLICATE_REQUEST, message="in flight")

    ep.IdempotencyService.check_and_create = staticmethod(still_pending)
    db = SessionLocal()
    try:
        r = answered(call(db, key))
    finally:
        ep.IdempotencyService.check_and_create = real
    assert getattr(r, "status", None) == "completed", f"a finished booking was answered {r}"
    assert abs(bal(db, TARGET) - before) == Decimal("25"), "the units moved once"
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
    test_l_transfer_read_after_the_booking_fails_once,
    test_m_distribute_read_after_the_booking_fails_once,
    test_n_a_lost_commit_is_not_known_and_the_key_finds_it,
    test_o_a_commit_that_never_ran_and_cannot_be_read,
    test_p_a_commit_that_never_ran_and_can_be_read_stays_a_refusal,
    test_q_an_earlier_commit_says_nothing_about_the_next_move,
    test_r_a_waterfall_leg_whose_answer_is_lost,
    test_s_the_agents_own_transfer,
    test_t_a_funding_whose_read_fails_after_a_booked_leg,
    test_u_a_repeat_that_cannot_look_the_key_up,
    test_v_a_half_paid_key_after_a_day,
    test_w_a_treasury_row_is_labeled_before_the_units_move,
    test_x_a_booking_finished_between_the_claim_and_the_lookup,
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
