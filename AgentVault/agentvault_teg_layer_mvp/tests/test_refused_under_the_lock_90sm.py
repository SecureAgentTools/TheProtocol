"""V0691 90-SM C6: a treasury payment refused under the row lock says why, in the words of the check before the lock.

The three treasury routes look at the balance, then the move looks again with the accounts locked. A payment that got
there in between left the second look to refuse, and it answered "Treasury transfer failed" (receive, distribute alike),
which tells an administrator nothing. Here the balance goes between the two looks, as it does then.

  - each route says "Insufficient ... balance", nothing is booked;
  - treasury/receive keeps the beginning "Insufficient agent balance", which a registry reads after its key was looked up;
  - any other failure of the move keeps its old words.

C7: a treasury move's history line that the emission policy leaves to the registry is logged as left to it, not as emitted.
C11: a payout whose sources were empty paid nothing and keeps no answer under its key: asked again once they are filled, it
is made, once.

Integration test (real Postgres, real endpoint code) against a THROWAWAY database (DATABASE_URL), never a production schema.
Runner style (python tests/test_refused_under_the_lock_90sm.py) so the CI job's "<passed>/<total> passed" gate reads it.
"""
import asyncio
import json
import os
import signal
import sys
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine, func                                   # noqa: E402
from sqlalchemy.orm import sessionmaker                                      # noqa: E402

from src.teg_core_service.database.models import (                          # noqa: E402
    Base, AgentTEGProfile, SystemConfig, TEGTransaction, TransactionStatus,
)
import src.teg_core_service.api.v1.endpoints_treasury as tr                  # noqa: E402
from src.teg_core_service.core.error_handling import TEGException           # noqa: E402

TREASURY = "did:theprotocol:teg_system_treasury"
FEECOLL = "teg:system:fee_collector"
AGENT = "did:theprotocol:under-the-lock-agent"

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
from src.teg_core_service.core.db_url import sync_engine_url                # noqa: E402
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)


async def _ledger_ok(*a, **k):
    return None

tr.require_ledger = _ledger_ok
_real_move = tr.TransferService.execute_transfer


def reset_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        for aid, b in [(AGENT, 100), (TREASURY, 1000), (FEECOLL, 50)]:
            db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(str(b)), audited_balance=Decimal(str(b)),
                                   locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=0,
                                   account_status="active"))
        db.add(SystemConfig(key="treasury_did", value=TREASURY))
        db.add(SystemConfig(key="fee_collection_address", value=FEECOLL))
        db.commit()
    finally:
        db.close()


def booked():
    """Completed moves: what a refusal must not leave."""
    db = SessionLocal()
    try:
        return db.query(func.count(TEGTransaction.transaction_id)).filter(
            TEGTransaction.status == TransactionStatus.COMPLETED).scalar()
    finally:
        db.close()


def refusal(route, request, payer=None, fails=None):
    """The route's refusal when, between its look and the move's, `payer` was emptied (or the move fails with `fails`)."""
    def _move(*, db, **kw):
        if payer:
            other = SessionLocal()
            try:
                other.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == payer).update(
                    {"token_balance": Decimal("0"), "audited_balance": Decimal("0")})
                other.commit()
            finally:
                other.close()
        if fails:
            raise ValueError(fails)
        return _real_move(db=db, **kw)

    tr.TransferService.execute_transfer = _move
    db = SessionLocal()
    try:
        asyncio.run(route(request=request, is_admin=True, db=db, idempotency_key=None))
    except TEGException as e:
        return e.status_code, e.message
    finally:
        tr.TransferService.execute_transfer = _real_move
        db.close()
    raise AssertionError("the payment was not refused")


def _transfer():
    return tr.TreasuryTransferRequest(target_agent_id=AGENT, amount=Decimal("5"), reason="admin_grant")


def _receive():
    return tr.TreasuryReceiveRequest(source_agent_id=AGENT, amount=Decimal("5"), reason="penalty")


def _distribute():
    return tr.FeeCollectorDistributeRequest(target_agent_id=AGENT, amount=Decimal("5"), reason="manual_payout")


def test_a_treasury_transfer_refused_under_the_lock_says_why():
    reset_db()
    assert refusal(tr.treasury_transfer, _transfer(), payer=TREASURY) == (400, "Insufficient treasury balance")
    assert booked() == 0


def test_a_treasury_receive_refused_under_the_lock_says_why():
    reset_db()
    status, words = refusal(tr.treasury_receive, _receive(), payer=AGENT)
    assert (status, words) == (400, "Insufficient agent balance for treasury receive") and booked() == 0, (status, words)


def test_a_fee_payout_refused_under_the_lock_says_why():
    reset_db()
    assert refusal(tr.fee_collector_distribute, _distribute(), payer=FEECOLL) == (400, "Insufficient fee_collector balance")
    assert booked() == 0


def test_any_other_failure_of_the_move_keeps_its_words():
    reset_db()
    for route, request, words in ((tr.treasury_transfer, _transfer(), "Treasury transfer failed"),
                                  (tr.treasury_receive, _receive(), "Treasury receive failed"),
                                  (tr.fee_collector_distribute, _distribute(), "fee_collector distribute failed")):
        assert refusal(route, request, fails="Balance integrity check failed") == (400, words)


def test_a_line_left_to_the_registry_is_not_said_to_be_emitted():
    said, keep = [], (tr.logger.info, tr._treasury_event_emitter.emit_tokens_transferred, tr.emission._teg_policy_cache)

    async def _yes(**kw):   # the emitter's answer for a line the policy keeps back is True, as for one it stored
        return True

    tr.logger.info = lambda words, *a, **k: said.append(str(words))
    tr._treasury_event_emitter.emit_tokens_transferred = _yes
    try:
        for allowed in (False, True):
            tr.emission._teg_policy_cache = {"TokensTransferred": allowed}   # a refresh replaces the dict
            asyncio.run(tr._emit_treasury_transfer_event(TREASURY, AGENT, "1", f"tx-{allowed}"))
    finally:
        tr.logger.info, tr._treasury_event_emitter.emit_tokens_transferred, tr.emission._teg_policy_cache = keep
    assert said == ["[TreasuryEventEmit] TokensTransferred of tx-False left to the registry (emission policy)",
                    "[TreasuryEventEmit] TokensTransferred emitted: tx-True"], said


def test_a_payout_that_paid_nothing_is_made_when_the_sources_were_filled():
    reset_db()
    db = SessionLocal()
    keep = tr._emit_treasury_transfer_event

    async def _quiet(*a, **k):
        return None

    def _sources(amount):
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id.in_([TREASURY, FEECOLL])).update(
            {"token_balance": Decimal(amount), "audited_balance": Decimal(amount)})
        db.commit()

    def _fund():
        return asyncio.run(tr.reward_fund(
            request=tr.RewardFundRequest(target_agent_id=AGENT, amount=Decimal("5"), reason="achievement"),
            is_admin=True, db=db, idempotency_key="achievement-7-first"))

    tr._emit_treasury_transfer_event = _quiet
    try:
        _sources("0")
        nothing = _fund()
        assert nothing.status_code == 400 and Decimal(json.loads(nothing.body)["funded_amount"]) == 0
        _sources("1000")
        assert _fund().status == "completed" and _fund().status == "completed"   # the second is the first's answer again
        db.expire_all()
        assert db.get(AgentTEGProfile, AGENT).token_balance == Decimal("105")
    finally:
        tr._emit_treasury_transfer_event = keep
        db.close()


TESTS = [
    test_a_treasury_transfer_refused_under_the_lock_says_why,
    test_a_treasury_receive_refused_under_the_lock_says_why,
    test_a_fee_payout_refused_under_the_lock_says_why,
    test_any_other_failure_of_the_move_keeps_its_words,
    test_a_line_left_to_the_registry_is_not_said_to_be_emitted,
    test_a_payout_that_paid_nothing_is_made_when_the_sources_were_filled,
]


def _alarm(signum, frame):
    raise TimeoutError("scenario hang (an event loop blocked in a lock wait) -- failing loud")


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
