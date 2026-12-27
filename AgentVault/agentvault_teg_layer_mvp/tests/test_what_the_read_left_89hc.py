"""V0689 89-HC, point 10 of its design: what the independent read of V0688 88-OS found in paths that move or hold units.

Each scenario is one of its points: a lock is released only by the transfer that set it, a record that is finished is never
written over, what breaks after the decision is told and counted as that, a commit whose answer was lost is read back before
anything is written over it, a refused hold act leaves the row free, the exchange reserve's floor is read under the lock.

Integration test (real Postgres, the real coordinator, protocol, store and routes, the far TEG of
test_cross_teg_partner_legs) against a THROWAWAY database (DATABASE_URL), never a production schema. Runner style
(python tests/test_what_the_read_left_89hc.py) for the CI job's "<passed>/<total> passed".
"""
import asyncio
import signal
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/tests")

import test_cross_teg_partner_legs as legs                                        # noqa: E402  (its module sets the environment)
from sqlalchemy import select, text                                               # noqa: E402

from src.teg_core_service.database import crud                                    # noqa: E402
from src.teg_core_service.database.models import (                                # noqa: E402
    AgentTEGProfile, CrossTEGTransfer, TEGFundsHold, TEGTransaction, TransactionStatus,
)
from src.teg_core_service.core.cross_teg import CrossTEGTransferRequest, coordinator  # noqa: E402
import src.teg_core_service.api.v1.endpoints_funds_hold as holds                  # noqa: E402
import src.teg_core_service.api.v1.endpoints_treasury as treasury                 # noqa: E402
import src.teg_core_service.core.funds_hold as fh                                 # noqa: E402

FAR = "teg-layer-amsterdam"
URL = "https://amsterdam.op.test:8443"
RESERVE = treasury._FX_RESERVE_DID


async def _no_event(*a, **k):
    return True


treasury._emit_treasury_transfer_event = _no_event


def fresh(bond="0"):
    """100 units at the sender, `bond` of them locked by something else (a stake, a bond), the far TEG a partner."""
    legs.reset()
    legs.COORD.store._since = None            # a fresh database: the ledger's note of its repeat is read anew
    legs.r._runtime_partners[:] = [{"teg_id": FAR, "url": URL}]
    legs.FACTORY.far = legs.FarTEG()
    if bond != "0":
        with legs.engine.begin() as c:
            c.execute(text("UPDATE agent_teg_profiles SET locked_balance = :b WHERE agent_id = :a"),
                      {"b": Decimal(bond), "a": legs.SENDER})


def request(tid, amount="10"):
    return CrossTEGTransferRequest(
        transfer_id=tid, correlation_id=tid, source_teg_id=legs.r.settings.teg_id, source_registry_id="registry-eu",
        source_agent_id=legs.SENDER, target_teg_id=FAR, target_registry_id="registry-x", target_teg_url=URL,
        target_agent_id="did:theprotocol:far", amount=Decimal(amount), authorization_token="t",
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=120), idempotency_key=tid)


def send(tid, amount="10"):
    return asyncio.run(legs.COORD.coordinate_transfer(request(tid, amount)))


def record(tid):
    db = legs.SessionLocal()
    try:
        row = db.query(CrossTEGTransfer).filter(CrossTEGTransfer.transfer_id == tid).one()
        return row.status.value, row.phase, row.lock_transaction_id
    finally:
        db.close()


def save(tid, amount="10"):
    r = request(tid, amount)
    return legs.COORD.store.save_source_coordination(
        transfer_id=tid, correlation_id=tid, source_agent_id=r.source_agent_id, target_agent_id=r.target_agent_id,
        target_teg_id=FAR, target_registry_id="registry-x", source_registry_id="registry-eu", amount=r.amount,
        currency="TEG", expires_at=r.expires_at, memo="")


def test_a_transfer_driven_again_after_an_abort_releases_only_its_own_lock():
    """The mark of the first lock stayed, the second run set no lock and its debit released somebody else's."""
    fresh(bond="25")

    class Refusing(legs.FarTEG):
        async def prepare_transfer(self, *a, **kw):
            raise RuntimeError("not prepared")

    legs.FACTORY.far = Refusing()
    assert not send("rl-again").success
    assert legs.balance(legs.SENDER) == (Decimal("100"), Decimal("25")), legs.balance(legs.SENDER)
    legs.FACTORY.far = legs.FarTEG()
    answer = send("rl-again")
    assert answer.success, answer.message
    assert legs.balance(legs.SENDER) == (Decimal("90"), Decimal("25")), legs.balance(legs.SENDER)
    assert record("rl-again") == ("completed", "done", None), record("rl-again")


def test_a_record_that_never_locked_releases_nothing():
    """The process ended between saving the record and the lock's commit: the sweeper released what was never locked."""
    fresh(bond="25")
    assert save("rl-unlocked") == "saved"
    with legs.engine.begin() as c:
        c.execute(text("UPDATE cross_teg_transfers SET expires_at = now() - interval '1 hour'"))
    stats = asyncio.run(legs.COORD.sweep_expired_coordinations())
    assert stats["aborted"] == 1, stats
    assert legs.balance(legs.SENDER) == (Decimal("100"), Decimal("25")), legs.balance(legs.SENDER)
    assert record("rl-unlocked")[0] == "compensated", record("rl-unlocked")


def _step(name, tid):
    protocol, store = legs.COORD.protocol, legs.COORD.store
    ten = Decimal("10")
    if name == "lock":
        return asyncio.run(protocol._lock_funds(tid, legs.SENDER, ten, request(tid).expires_at)).locked
    if name == "failed":
        return store.mark_failed(tid, "Remote prepare failed")
    if name == "release":
        return asyncio.run(protocol._compensate_transfer(tid, legs.SENDER, ten, "Remote prepare failed"))
    if name == "decide":
        return store.decide_commit(tid, lambda session: protocol.book_debit(session, request(tid)))
    return save(tid)


def test_a_second_request_that_meets_the_end_of_the_first_leaves_only_the_others_lock():
    """An abort writes "failed" first and releases afterwards, and the sweep can end a record before its lock: in every
    order of the two requests only the bond's 25 stay locked, and 10 are paid once or not at all."""
    cases = {
        "abort ended": ["save", "lock", "failed", "release", "save", "lock", "decide"],
        "second between failed and release": ["save", "lock", "failed", "save", "release", "lock", "decide"],
        "second lock before the release": ["save", "lock", "failed", "save", "lock", "release", "decide"],
        "first ended after failed": ["save", "lock", "failed", "save", "lock", "decide"],
        "swept before the lock": ["save", "release", "lock", "decide"],
    }
    wrong = {}
    for i, (name, order) in enumerate(cases.items()):
        tid = f"rl-race-{i}"
        fresh(bond="25")
        said = [(step, _step(step, tid)) for step in order]
        if said[-1][1] is not True:          # what coordinate_transfer does after a decision that was not kept
            _step("failed", tid)
            _step("release", tid)
        balance, locked = legs.balance(legs.SENDER)
        if locked != Decimal("25") or balance not in (Decimal("100"), Decimal("90")):
            wrong[name] = (str(balance), str(locked), record(tid), said)
    assert not wrong, wrong


def test_a_prepare_from_the_other_side_does_not_take_over_a_record():
    fresh()
    assert save("rl-mine") == "saved"
    theirs = {"source_teg_id": FAR, "source_agent_id": "did:theprotocol:far", "target_agent_id": legs.RECIPIENT,
              "amount": "10", "correlation_id": "rl-mine"}
    try:
        legs.COORD.store.save_target_coordination("rl-mine", theirs)
        raise AssertionError("a record this ledger leads was taken over")
    except ValueError:
        pass
    assert legs.COORD.store.get_coordination("rl-mine").role == "source"
    legs.COORD.store.save_target_coordination("rl-theirs", theirs)
    legs.COORD.store.mark_completed("rl-theirs")
    legs.COORD.store.save_target_coordination("rl-theirs", theirs)
    assert legs.COORD.store.get_coordination("rl-theirs").status.value == "completed"


def test_a_finished_or_running_record_is_not_written_over():
    fresh()
    assert send("rl-done").success
    before = record("rl-done")
    assert save("rl-done") == "decided" and record("rl-done") == before, (before, record("rl-done"))
    assert save("rl-runs") == "saved"
    assert save("rl-runs") == "in_flight"
    again = send("rl-done")
    assert again.success and "replay" in again.message, again.message


def test_what_breaks_after_the_decision_is_a_partial_commit():
    """It ran through the abort path: the far TEG was told to abort, the caller got a bare failure, nothing was counted."""
    fresh()
    counter = coordinator.CROSS_TEG_PARTIAL_COMMIT_TOTAL.labels(teg_id=str(legs.COORD.teg_id))
    before, real = counter._value.get(), legs.COORD._commit_remote

    async def breaks(*a, **kw):
        raise RuntimeError("broke after the decision")

    legs.COORD._commit_remote = breaks
    try:
        answer = send("rl-after")
    finally:
        legs.COORD._commit_remote = real
    assert not answer.success and answer.error_code == "PARTIAL_COMMIT", (answer.error_code, answer.message)
    assert [c for c in legs.FACTORY.far.calls if c[0] == "abort"] == [], legs.FACTORY.far.calls
    assert counter._value.get() == before + 1, "not counted"
    assert record("rl-after")[:2] == ("completed", "commit"), record("rl-after")


def _with_the_answer_of_a_commit_lost(db, committed):
    """`db` whose commit gives an error once, after the database has done it, as soon as `committed()` sees it."""
    real, lost = db.commit, []

    def commit():
        real()
        if not lost and committed():
            lost.append(True)
            raise RuntimeError("server closed the connection unexpectedly")

    db.commit = commit
    return lost


def _completed(kind):
    db = legs.SessionLocal()
    try:
        return db.query(TEGTransaction).filter(TEGTransaction.transaction_type == kind,
                                               TEGTransaction.status == TransactionStatus.COMPLETED).count() > 0
    finally:
        db.close()


def test_a_transfer_whose_commit_answer_was_lost_is_completed_not_failed():
    """FAILED was written over the completed row: its key became free and a retry paid again."""
    fresh()
    db = legs.SessionLocal()
    try:
        lost = _with_the_answer_of_a_commit_lost(db, lambda: _completed("transfer"))
        moved = crud.TransferService.execute_transfer(db, legs.SENDER, legs.RECIPIENT, Decimal("10"),
                                                      fee_amount=Decimal("0"))
        assert lost and moved.status == TransactionStatus.COMPLETED, (lost, moved.status)
    finally:
        db.close()
    assert _completed("transfer") and legs.balance(legs.RECIPIENT)[0] == Decimal("10")


def test_an_issuance_whose_commit_answer_was_lost_is_completed_not_failed():
    fresh()
    db = legs.SessionLocal()
    try:
        lost = _with_the_answer_of_a_commit_lost(db, lambda: _completed("issuance"))
        made = crud.TransferService.execute_issuance(db, legs.RECIPIENT, Decimal("5"))
        assert lost and made.status == TransactionStatus.COMPLETED, (lost, made.status)
    finally:
        db.close()
    assert _completed("issuance") and legs.balance(legs.RECIPIENT)[0] == Decimal("5")


def test_a_refused_hold_act_leaves_the_row_free():
    fresh()
    db = legs.SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        db.add(TEGFundsHold(hold_id="fh_rl", agent_id=legs.SENDER, amount=None, source="admin",
                            mode="enforce", act_id="place-rl-0001", placed_at=now, expires_at=now + timedelta(days=1),
                            released_at=now, release_reason="released", release_act_id="release-rl-0001"))
        db.commit()
    finally:
        db.close()
    session = legs.SessionLocal()
    try:
        try:
            asyncio.run(holds.release_hold("fh_rl", holds.ReleaseHold(act_id="release-rl-0002", reason="released"),
                                           True, session))
            raise AssertionError("a released hold was released again")
        except Exception as e:  # noqa: BLE001
            assert getattr(e, "status_code", None) == 409, repr(e)
        with legs.engine.begin() as c:        # NOWAIT: fails at once if the refused act still holds the row
            c.execute(select(TEGFundsHold.hold_id).where(TEGFundsHold.hold_id == "fh_rl").with_for_update(nowait=True))
    finally:
        session.close()


def test_the_exchange_floor_is_read_under_the_lock():
    """The floor was asked before the lock: two moves of the same moment both passed it and took the reserve below it."""
    fresh()
    with legs.engine.begin() as c:
        c.execute(text("INSERT INTO agent_teg_profiles (agent_id, token_balance, audited_balance, locked_balance, "
                       "wrapped_balance, reputation_score, account_status) VALUES (:a, 100, 100, 0, 0, 0, 'active')"),
                  {"a": RESERVE})
    real = crud.TransferService.execute_transfer

    def after_another_move(*a, **kw):
        with legs.engine.begin() as c:
            c.execute(text("UPDATE agent_teg_profiles SET token_balance = 60, audited_balance = 60 WHERE agent_id = :a"),
                      {"a": RESERVE})
        return real(*a, **kw)

    crud.TransferService.execute_transfer = after_another_move
    db = legs.SessionLocal()
    try:
        move = treasury.FxMoveRequest(from_did="@fx_reserve", to_did=legs.RECIPIENT, amount=Decimal("40"),
                                      floor=Decimal("50"), idempotency_key="rl-floor-0001")
        try:
            asyncio.run(treasury.fx_move(move, True, db, None))
            raise AssertionError("moved below the floor")
        except Exception as e:  # noqa: BLE001
            assert getattr(e, "status_code", None) == 400 and "floor" in str(getattr(e, "message", e)), repr(e)
    finally:
        crud.TransferService.execute_transfer = real
        db.close()
    assert legs.balance(RESERVE)[0] == Decimal("60") and legs.balance(legs.RECIPIENT)[0] == Decimal("0")


TESTS = [
    test_a_transfer_driven_again_after_an_abort_releases_only_its_own_lock,
    test_a_record_that_never_locked_releases_nothing,
    test_a_finished_or_running_record_is_not_written_over,
    test_a_second_request_that_meets_the_end_of_the_first_leaves_only_the_others_lock,
    test_a_prepare_from_the_other_side_does_not_take_over_a_record,
    test_what_breaks_after_the_decision_is_a_partial_commit,
    test_a_transfer_whose_commit_answer_was_lost_is_completed_not_failed,
    test_an_issuance_whose_commit_answer_was_lost_is_completed_not_failed,
    test_a_refused_hold_act_leaves_the_row_free,
    test_the_exchange_floor_is_read_under_the_lock,
]


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, legs._alarm)
    for t in TESTS:
        signal.alarm(60)
        try:
            t()
            print(f"PASS  {t.__name__}")
        except BaseException as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {str(e)[:400]}")
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
