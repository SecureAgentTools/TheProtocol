"""V0688 88-OS: every debit reads the balance it checks under the row's lock, and a send to another TEG writes its debit
together with its decision.

Integration test (real Postgres; the real route's coordinator, protocol and store, with the far TEG of
test_cross_teg_partner_legs) against a THROWAWAY database (DATABASE_URL), never a production schema. The tables carry the
balance floor the migrations give them. Runner style (python tests/test_balance_row_locks_88os.py) for the CI job's
"<passed>/<total> passed".
"""
import asyncio
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/tests")

import test_cross_teg_partner_legs as legs                                        # noqa: E402  (its module sets the environment)
from sqlalchemy import text                                                       # noqa: E402

from src.teg_core_service.database import crud                                    # noqa: E402
from src.teg_core_service.database.models import CrossTEGTransfer, TEGTransaction  # noqa: E402
from src.teg_core_service.core.cross_teg import CrossTEGTransferRequest           # noqa: E402
from src.teg_core_service.core.cross_teg import coordination_store                # noqa: E402

FAR = "teg-layer-amsterdam"
URL = "https://amsterdam.op.test:8443"


def fresh():
    """A new database with 100 units at the sender, the balance floor on, and the far TEG a partner."""
    legs.reset()
    with legs.engine.begin() as c:
        c.execute(text("ALTER TABLE agent_teg_profiles ADD CONSTRAINT chk_teg_token_balance_nonneg CHECK (token_balance >= 0)"))
    legs.r._runtime_partners[:] = [{"teg_id": FAR, "url": URL}]
    legs.FACTORY.far = legs.FarTEG()


def request(tid, amount):
    now = datetime.now(timezone.utc)
    return CrossTEGTransferRequest(
        transfer_id=tid, correlation_id=tid, source_teg_id=legs.r.settings.teg_id, source_registry_id="registry-eu",
        source_agent_id=legs.SENDER, target_teg_id=FAR, target_registry_id="registry-x", target_teg_url=URL,
        target_agent_id="did:theprotocol:far", amount=Decimal(amount), authorization_token="t",
        expires_at=now + timedelta(seconds=120), idempotency_key=tid)


def send(tid, amount):
    return asyncio.run(legs.COORD.coordinate_transfer(request(tid, amount)))


def between(hook):
    """A far TEG whose prepare of the first transfer lets `hook` happen: after the lock, before the debit."""
    class Between(legs.FarTEG):
        ran = False

        async def prepare_transfer(self, transfer_id, request_data, auth_token):
            answer = await super().prepare_transfer(transfer_id, request_data, auth_token)
            if not Between.ran:
                Between.ran = True
                await hook()
            return answer

    legs.FACTORY.far = Between()


def committed():
    return [tid for what, tid in legs.FACTORY.far.calls if what == "commit"]


def aborted():
    return [tid for what, tid in legs.FACTORY.far.calls if what == "abort"]


def record(tid):
    db = legs.SessionLocal()
    try:
        row = db.query(CrossTEGTransfer).filter(CrossTEGTransfer.transfer_id == tid).one()
        debit = db.query(TEGTransaction).filter(TEGTransaction.transaction_id == tid).count()
        return row.status.value, row.phase, debit
    finally:
        db.close()


def local(amount, receiver):
    db = legs.SessionLocal()
    try:
        crud.TransferService.execute_transfer(db, legs.SENDER, receiver, Decimal(amount), fee_amount=Decimal("0"))
    finally:
        db.close()


def test_two_sends_of_the_whole_balance_at_once_credit_one():
    fresh()
    second = {}

    async def meanwhile():
        second["answer"] = await legs.COORD.coordinate_transfer(request("os-second", "100"))

    between(meanwhile)
    first = send("os-first", "100")
    assert second["answer"].success, second["answer"].message
    assert not first.success and first.error_code == "INSUFFICIENT_BALANCE", (first.error_code, first.message)
    assert committed() == ["os-second"], legs.FACTORY.far.calls
    assert aborted() == ["os-first"], legs.FACTORY.far.calls
    assert legs.balance(legs.SENDER) == (Decimal("0"), Decimal("0"))
    assert record("os-first") == ("compensated", "abort", 0), record("os-first")


def test_a_local_transfer_between_the_lock_and_the_debit_ends_the_send():
    fresh()

    async def meanwhile():
        local("100", legs.RECIPIENT)

    between(meanwhile)
    answer = send("os-gap", "100")
    assert not answer.success and answer.error_code == "INSUFFICIENT_BALANCE", (answer.error_code, answer.message)
    assert committed() == [] and aborted() == ["os-gap"], legs.FACTORY.far.calls
    assert legs.balance(legs.SENDER) == (Decimal("0"), Decimal("0"))
    assert legs.balance(legs.RECIPIENT)[0] == Decimal("100")
    assert record("os-gap")[2] == 0


def test_the_debit_is_written_when_the_far_teg_is_first_told_to_commit():
    """The process ends right after the decision's transaction: nothing has asked the far TEG, and the debit is there."""
    fresh()

    class Ended(BaseException):
        pass

    async def end(*a, **kw):
        raise Ended()

    kept = legs.COORD._commit_all_participants
    legs.COORD._commit_all_participants = end
    try:
        try:
            send("os-end", "10")
            raise AssertionError("the process did not end")
        except Ended:
            pass
    finally:
        legs.COORD._commit_all_participants = kept
    assert committed() == []
    assert record("os-end") == ("completed", "commit", 1), record("os-end")
    assert legs.balance(legs.SENDER) == (Decimal("90"), Decimal("0"))


def test_a_debit_the_database_refuses_moves_nothing():
    fresh()
    with legs.engine.begin() as c:
        c.execute(text("CREATE OR REPLACE FUNCTION os_refuse() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                       "IF NEW.token_balance < OLD.token_balance THEN RAISE EXCEPTION 'no debit today'; END IF; "
                       "RETURN NEW; END $$"))
        c.execute(text("CREATE TRIGGER os_refuse BEFORE UPDATE ON agent_teg_profiles FOR EACH ROW EXECUTE FUNCTION os_refuse()"))
    answer = send("os-refused", "10")
    assert not answer.success, answer.message
    assert answer.message == "Failed to lock funds: the debit was not written, nothing was committed", answer.message
    assert committed() == [] and aborted() == ["os-refused"], legs.FACTORY.far.calls
    assert legs.balance(legs.SENDER) == (Decimal("100"), Decimal("0"))
    assert record("os-refused") == ("compensated", "abort", 0), record("os-refused")


def decide_with_a_lost_answer(tid, ends):
    """The decision's commit gives no answer while the database still has it open: a second connection holds the record with
    the decision written and not committed, and `ends` it ("commit", "rollback" or never) a second later. What the store says,
    and after how long."""
    store = legs.COORD.store
    real = store._db_factory
    store.save_source_coordination(
        transfer_id=tid, correlation_id=tid, source_agent_id=legs.SENDER, target_agent_id="did:theprotocol:far",
        target_teg_id=FAR, target_registry_id="registry-x", source_registry_id="registry-eu", amount=Decimal("10"),
        currency="TEG", expires_at=datetime.now(timezone.utc) + timedelta(seconds=120), memo="")
    holder = legs.engine.connect()
    open_write, timers = [], []

    def once():                                  # the decision's own session; what reads afterwards gets the real ones
        store._db_factory = real
        inner = real()
        session = next(inner)

        def lost():
            session.rollback()                   # the database's still open write is the holder's from here on
            open_write.append(holder.begin())
            holder.execute(text("UPDATE cross_teg_transfers SET status = 'COMPLETED', phase = 'commit' "
                                "WHERE transfer_id = :t"), {"t": tid})
            if ends:
                timers.append(threading.Timer(1.0, getattr(open_write[0], ends)))
                timers[0].start()
            raise RuntimeError("server closed the connection unexpectedly")

        session.commit = lost
        try:
            yield session
        finally:
            session.close()

    store._db_factory = once
    try:
        started = time.monotonic()
        said = store.decide_commit(tid, lambda session: None)
        return said, time.monotonic() - started
    finally:
        store._db_factory = real
        for timer in timers:
            timer.join()
        if open_write and open_write[0].is_active:
            open_write[0].rollback()
        holder.close()


def test_a_lost_answer_is_read_back_only_when_the_write_has_ended():
    """A plain read saw the record before the write and called it not written: the payer was told that no funds moved."""
    fresh()
    said, took = decide_with_a_lost_answer("os-lost-kept", "commit")
    assert said is True and took >= 0.9, (said, took)
    said, took = decide_with_a_lost_answer("os-lost-undone", "rollback")
    assert said is False and took >= 0.9, (said, took)
    waited, coordination_store.DECISION_READ_WAIT = coordination_store.DECISION_READ_WAIT, "1s"
    try:
        said, took = decide_with_a_lost_answer("os-lost-open", None)
    finally:
        coordination_store.DECISION_READ_WAIT = waited
    assert said is None and 0.9 <= took < 10, (said, took)


TESTS = [
    test_two_sends_of_the_whole_balance_at_once_credit_one,
    test_a_local_transfer_between_the_lock_and_the_debit_ends_the_send,
    test_the_debit_is_written_when_the_far_teg_is_first_told_to_commit,
    test_a_debit_the_database_refuses_moves_nothing,
    test_a_lost_answer_is_read_back_only_when_the_write_has_ended,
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
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {str(e)[:600]}")
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
