"""V0678 78-HS: GET /admin/fx/move/{idempotency_key} reads what the TEG holds under ONE fx/move leg's key, and moves nothing.

A registry closing a held swap dead letter (phase swap_unknown) reads each of the swap's legs by its key. The replay of POST
/fx/move under a key is no read: on a leg that never ran it runs the leg. This read is one SELECT of the transactions under
fxref:<key>: no write, no balance read, no event (session-lead's terms, work room 2828).

  - a key that never ran reads no execution, and the TEG's balances and transaction count are the same before and after;
  - a leg that moved reads its one completed execution (the system account named as fx/move names it), the same twice, and the
    read changes nothing;
  - a failed and a pending execution read as they stand (pending: in flight; failed only: not moved);
  - the route holds no statement that can move, write or emit;
  - an empty or an overlong key is refused.

Integration test (real Postgres, real endpoint code) against a THROWAWAY database (DATABASE_URL), never a production schema. Runner
style (python tests/test_fx_move_read_v0678.py) so the CI job's "<passed>/<total> passed" gate reads it.

Mutation-verify: a read that calls AgentCRUD.get_or_create (it creates a profile) or the replay of fx_move fails the first two
scenarios; one that ignores PENDING fails the third.
"""
import ast
import inspect
import os
import signal
import sys
import asyncio
import uuid
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine, func, text                            # noqa: E402
from sqlalchemy.orm import sessionmaker                                     # noqa: E402

from src.teg_core_service.database.models import (                         # noqa: E402
    Base, AgentTEGProfile, SystemConfig, TEGTransaction, TransactionStatus,
)
import src.teg_core_service.api.v1.endpoints_treasury as tr                 # noqa: E402
from src.teg_core_service.core.error_handling import TEGException          # noqa: E402

RESERVE = tr._FX_RESERVE_DID
FEECOLL = "teg:system:fee_collector"
TREASURY = "did:theprotocol:teg_system_treasury"
SENDER = "did:theprotocol:fx-read-sender"

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
from src.teg_core_service.core.db_url import sync_engine_url               # noqa: E402
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)
FXREF_LIVE = ("CREATE UNIQUE INDEX IF NOT EXISTS uq_teg_tx_fxref_live ON teg_transactions (attached_message) "
              "WHERE attached_message LIKE 'fxref:%' AND status IN ('pending', 'completed') "
              "AND timestamp > '2026-06-13T00:00:00+00:00'")


async def _ledger_ok(*a, **k):
    return None

tr.require_ledger = _ledger_ok


def reset_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text(FXREF_LIVE))
    db = SessionLocal()
    try:
        for aid, b in [(SENDER, 100), (RESERVE, 50), (FEECOLL, 0), (TREASURY, 1000)]:
            db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(str(b)), audited_balance=Decimal(str(b)),
                                   locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=0,
                                   account_status="active"))
        db.add(SystemConfig(key="fee_collection_address", value=FEECOLL))
        db.add(SystemConfig(key="treasury_did", value=TREASURY))
        db.commit()
    finally:
        db.close()


def state():
    """Every balance, the number of profiles and of transactions: what a read must leave as it found."""
    db = SessionLocal()
    try:
        return ({r.agent_id: r.token_balance for r in db.query(AgentTEGProfile).all()},
                db.query(func.count(TEGTransaction.transaction_id)).scalar())
    finally:
        db.close()


def read(key):
    db = SessionLocal()
    try:
        return asyncio.run(tr.fx_move_read(idempotency_key=key, is_admin=True, db=db))
    finally:
        db.close()


def fx_move(from_did, to_did, amount, key):
    db = SessionLocal()
    try:
        req = tr.FxMoveRequest(from_did=from_did, to_did=to_did, amount=Decimal(str(amount)), reason="test", idempotency_key=key)
        return asyncio.run(tr.fx_move(request=req, is_admin=True, db=db))
    finally:
        db.close()


def test_a_key_that_never_ran_reads_nothing_and_moves_nothing():
    reset_db()
    before = state()
    out = read("fx-read-never-ran")
    assert out.executions == [] and out.moved is False and out.in_flight is False, out
    assert state() == before, "the read of a key that never ran changed the TEG"


def test_a_leg_that_moved_reads_its_one_completed_execution_and_the_read_changes_nothing():
    reset_db()
    fx_move(SENDER, "@fx_reserve", 7, "fx-read-lock")
    before = state()
    out = read("fx-read-lock")
    assert out.moved is True and out.in_flight is False and len(out.executions) == 1, out
    e = out.executions[0]
    assert (e.status, e.from_did, e.to_did, e.amount) == ("completed", SENDER, "@fx_reserve", Decimal("7")), e
    assert read("fx-read-lock") == out, "the same answer twice"
    assert state() == before, "the read changed the TEG"


def test_a_failed_and_a_pending_execution_read_as_they_stand():
    reset_db()
    db = SessionLocal()
    try:
        for key, st in (("fx-read-held", TransactionStatus.FAILED), ("fx-read-held", TransactionStatus.PENDING),
                        ("fx-read-failed", TransactionStatus.FAILED)):
            db.add(TEGTransaction(transaction_id=str(uuid.uuid4()), sender_agent_id=SENDER, receiver_agent_id=RESERVE,
                                  amount=Decimal("3"), status=st, transaction_type="transfer", attached_message=f"fxref:{key}"))
            db.commit()
    finally:
        db.close()
    before = state()
    held, failed = read("fx-read-held"), read("fx-read-failed")
    assert [e.status for e in held.executions] == ["failed", "pending"] and held.moved is False and held.in_flight is True, held
    assert [e.status for e in failed.executions] == ["failed"] and failed.moved is False and failed.in_flight is False, failed
    assert state() == before


def test_the_read_holds_no_statement_that_can_move_write_or_emit():
    tree = ast.parse(inspect.getsource(tr.fx_move_read))
    called = {getattr(n.func, "attr", None) or getattr(n.func, "id", None) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    forbidden = {"add", "commit", "flush", "delete", "merge", "execute", "execute_transfer", "get_or_create", "get_balance", "emit",
                 "require_ledger", "fx_move", "update"}
    assert not called & forbidden, called & forbidden


def test_an_empty_or_an_overlong_key_is_refused():
    reset_db()
    before = state()
    for key in ("", " ", "k" * 129):
        try:
            read(key)
        except TEGException as e:
            assert e.status_code == 422, e.status_code
            continue
        raise AssertionError(f"key {key[:10]!r} was read")
    assert state() == before


TESTS = [
    test_a_key_that_never_ran_reads_nothing_and_moves_nothing,
    test_a_leg_that_moved_reads_its_one_completed_execution_and_the_read_changes_nothing,
    test_a_failed_and_a_pending_execution_read_as_they_stand,
    test_the_read_holds_no_statement_that_can_move_write_or_emit,
    test_an_empty_or_an_overlong_key_is_refused,
]


def _alarm(signum, frame):
    raise TimeoutError("scenario exceeded 60 s (a hang is the failure)")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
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
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
