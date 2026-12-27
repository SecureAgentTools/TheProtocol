"""V0689 89-HC: a decided two-phase transfer is carried out by both ledgers, however often the line or a process breaks.

Two ledgers, each with its own database on a real Postgres, each with its real coordinator, protocol and store. Between them a
line that can lose the request or the answer of the commit; a process that ends is an exception nothing catches, followed by
a new coordinator on the same database. After the repeat: one debit, one credit, one fee, the sums exact, the phase "done".

  lost       the commit request, or its answer
  ended      the paying process, after the decision (which is the debit) and after the credit
  twice      two repeats of one record at the same moment book once
  silent     a paid ledger that does not answer keeps the record open, and is asked once per round
  old        a record older than the first "done" one is a finished one and is not asked
  earlier    a record an earlier release decided without its debit gets the debit, then the credit
  decided    is never undone: not by the sweep, an abort or a compensation
  prepared   is said only when the paid ledger stored it
  again      the same transfer asked again is finished first and only then answered as completed

Run: python tests/test_decided_move_is_carried_out_89hc.py   (inside a container with the TEG deps)
"""
import asyncio
import os
import signal
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from src.teg_core_service.core.db_url import sync_engine_url
from src.teg_core_service.database.models import (
    Base, AgentTEGProfile, CrossTEGTransfer, CrossTEGTransferStatus as S, TEGTransaction)
from src.teg_core_service.core.cross_teg.coordinator import DistributedTransactionCoordinator, NOT_CONFIRMED
from src.teg_core_service.core.cross_teg.messages import CrossTEGTransferRequest
from src.teg_core_service.core.cross_teg.protocol import CrossTEGTransferProtocol
from src.teg_core_service.core.cross_teg import sweeper as sw

PAYING, PAID = "teg-paying", "teg-paid"
PAYER, PAYEE, FEES = "did:theprotocol:payer", "did:theprotocol:payee", "teg:system:fee_collector"
FEE = Decimal("0.05")   # 0.5 % of 10

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
_URL = make_url(sync_engine_url(_raw))
_PAID_DB = f"{_URL.database}_paid89hc"


def _make_paid_database():
    admin = create_engine(_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{_PAID_DB}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{_PAID_DB}"'))
    admin.dispose()


class Ledger:
    def __init__(self, teg_id, url):
        self.teg_id = teg_id
        self.engine = create_engine(url)
        self.sessions = sessionmaker(bind=self.engine, autocommit=False, autoflush=False)

    def db(self):
        session = self.sessions()
        try:
            yield session
        finally:
            session.close()

    def fresh(self, **balances):
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)
        with self.sessions() as s:
            for agent, units in balances.items():
                s.add(AgentTEGProfile(agent_id=agent, token_balance=Decimal(units), audited_balance=Decimal(units),
                                      locked_balance=Decimal("0"), reputation_score=0, account_status="active"))
            s.commit()

    def worker(self, client_factory):
        """A new coordinator on this ledger's database: what a start of the process makes."""
        protocol = CrossTEGTransferProtocol(self.teg_id, self.db)
        return DistributedTransactionCoordinator(self.teg_id, protocol, client_factory, self.db)

    def balance(self, agent):
        with self.sessions() as s:
            p = s.get(AgentTEGProfile, agent)
            return (p.token_balance, p.locked_balance or Decimal("0"))

    def bookings(self, tid):
        with self.sessions() as s:
            return sorted((t.sender_agent_id, t.receiver_agent_id, t.amount)
                          for t in s.query(TEGTransaction).filter(TEGTransaction.transaction_id.like(f"{tid}%")))

    def record(self, tid):
        with self.sessions() as s:
            r = s.get(CrossTEGTransfer, tid)
            return None if r is None else (str(getattr(r.status, "value", r.status)).lower(), r.phase)


A = Ledger(PAYING, _URL)
B = None   # made after its database


class Ended(BaseException):
    """The process is gone: nothing catches this."""


class Line:
    """The way to the paid ledger. `lose` is "request", "answer" or None; `die` ends the paying process before the commit
    reaches the paid ledger ("before") or after it has credited ("after")."""

    def __init__(self):
        self.paid = B.worker(None)
        self.lose = self.die = None
        self.asked = []
        self.aborted = []
        self.meet = None

    def __call__(self, teg_id, url_hint=None):
        return self

    async def prepare_transfer(self, transfer_id, request_data, auth_token):
        await self.paid.handle_incoming_message(
            "prepare_request", {"transfer_id": transfer_id, "data": request_data, "auth_token": auth_token})
        return {"status": "prepared", "transfer_id": transfer_id}

    async def commit_transfer(self, transfer_id, auth_token, asked_again=False):
        self.asked.append((transfer_id, asked_again))
        if self.die == "before":
            raise Ended()
        if self.lose == "request":
            raise ConnectionError("the request is lost")
        if self.meet is not None:
            self.meet.wait()
        await self.paid.handle_incoming_message("commit_request", {"transfer_id": transfer_id, "auth_token": auth_token})
        if self.die == "after":
            raise Ended()
        if self.lose == "answer":
            raise ConnectionError("the answer is lost")
        return {"status": "committed", "transfer_id": transfer_id}

    async def abort_transfer(self, transfer_id, reason, auth_token):
        self.aborted.append(transfer_id)
        return {"status": "aborted", "transfer_id": transfer_id}


def stand():
    A.fresh(**{PAYER: "100"})
    B.fresh(**{PAYEE: "0", FEES: "0"})
    line = Line()
    return line, A.worker(line)


def request(tid, amount="10"):
    return CrossTEGTransferRequest(
        transfer_id=tid, correlation_id=tid, source_teg_id=PAYING, source_registry_id="registry-a", source_agent_id=PAYER,
        target_teg_id=PAID, target_registry_id="registry-b", target_agent_id=PAYEE, amount=Decimal(amount),
        authorization_token="t", idempotency_key=tid, expires_at=datetime.now(timezone.utc) + timedelta(seconds=120))


def send(coordinator, tid, amount="10"):
    return asyncio.run(coordinator.coordinate_transfer(request(tid, amount)))


def repeat(coordinator, quiet=0):
    return [r.transfer_id for r in asyncio.run(coordinator.finish_open_commits(older_than_s=quiet))]


def whole(tid):
    """One debit, one credit, one fee, the sums exact, and both records say so."""
    assert A.balance(PAYER) == (Decimal("90"), Decimal("0")), f"the payer: {A.balance(PAYER)}"
    assert B.balance(PAYEE)[0] == Decimal("10") - FEE, f"the payee: {B.balance(PAYEE)}"
    assert B.balance(FEES)[0] == FEE, f"the fee: {B.balance(FEES)}"
    assert len(A.bookings(tid)) == 1, A.bookings(tid)
    assert sum(amount for _, receiver, amount in B.bookings(tid) if receiver == PAYEE) == Decimal("10") - FEE, B.bookings(tid)
    assert A.record(tid) == ("completed", "done"), A.record(tid)


def open_after(tid, credited):
    """Debited here, not confirmed: the record stays open."""
    assert A.balance(PAYER) == (Decimal("90"), Decimal("0")), f"the payer: {A.balance(PAYER)}"
    assert B.balance(PAYEE)[0] == (Decimal("10") - FEE if credited else 0), f"the payee: {B.balance(PAYEE)}"
    assert A.record(tid) == ("completed", "commit"), A.record(tid)


def test_control_a_transfer_over_a_whole_line():
    line, paying = stand()
    res = send(paying, "hc-ok")
    assert res.success, res.message
    whole("hc-ok")
    assert repeat(paying) == [], "a finished transfer is asked again"


def test_the_commit_request_is_lost():
    line, paying = stand()
    line.lose = "request"
    res = send(paying, "hc-req")
    assert (res.success, res.error_code, res.message) == (False, "PARTIAL_COMMIT", NOT_CONFIRMED), (res.error_code, res.message)
    open_after("hc-req", credited=False)
    assert paying.store.open_commits()[0] == 1
    line.lose = None
    assert repeat(paying) == ["hc-req"]
    whole("hc-req")
    assert paying.store.open_commits() == (0, None)
    assert line.asked[-1] == ("hc-req", True), "a repeat says that it is one, so that it does not count against the peer"


def test_the_answer_is_lost():
    line, paying = stand()
    line.lose = "answer"
    res = send(paying, "hc-ans")
    assert res.error_code == "PARTIAL_COMMIT", (res.error_code, res.message)
    open_after("hc-ans", credited=True)
    line.lose = None
    assert repeat(paying) == ["hc-ans"]
    whole("hc-ans")


def test_the_paying_process_ends_after_the_decision():
    line, paying = stand()
    line.die = "before"
    try:
        send(paying, "hc-end1")
        raise AssertionError("the process went on")
    except Ended:
        pass
    open_after("hc-end1", credited=False)
    line.die = None
    assert repeat(A.worker(line)) == ["hc-end1"]
    whole("hc-end1")


def test_the_paying_process_ends_after_the_credit():
    line, paying = stand()
    line.die = "after"
    try:
        send(paying, "hc-end2")
        raise AssertionError("the process went on")
    except Ended:
        pass
    open_after("hc-end2", credited=True)
    line.die = None
    assert repeat(A.worker(line)) == ["hc-end2"]
    whole("hc-end2")


def test_two_repeats_at_the_same_moment_book_once():
    """Two rounds of the repeat at the same moment: one of them claims the record, the paid ledger is asked once."""
    line, paying = stand()
    line.lose = "request"
    send(paying, "hc-two")
    with A.engine.begin() as c:
        c.execute(text("UPDATE cross_teg_transfers SET updated_at = now() - interval '1 hour' WHERE transfer_id = 'hc-two'"))
    lines = [Line(), Line()]
    meet = threading.Barrier(2, timeout=20)
    done = []

    class Slow(Line):
        async def commit_transfer(self, transfer_id, auth_token, asked_again=False):
            time.sleep(0.5)                       # the record stays open while the other round looks for it
            return await super().commit_transfer(transfer_id, auth_token, asked_again)

    lines = [Slow(), Slow()]

    def one(own):
        worker = A.worker(own)
        meet.wait()
        try:
            done.append([r.transfer_id for r in asyncio.run(worker.finish_open_commits(older_than_s=5))])
        except BaseException as e:  # noqa: BLE001 (handed to the test)
            done.append(e)

    threads = [threading.Thread(target=one, args=(own,), daemon=True) for own in lines]
    for t in threads:
        t.start()
    for t in threads:
        t.join(40)
    assert sorted(done, key=str) == [["hc-two"], []] or sorted(done, key=str) == [[], ["hc-two"]], done
    assert [a for own in lines for a in own.asked] == [("hc-two", True)], [own.asked for own in lines]
    whole("hc-two")


def test_a_paid_ledger_that_is_silent_keeps_the_record_open_and_is_asked_once_a_round():
    line, paying = stand()
    line.lose = "request"
    send(paying, "hc-s1", "4")
    send(paying, "hc-s2", "6")
    line.asked.clear()
    assert repeat(paying) == []
    assert len(line.asked) == 1, f"a silent ledger was asked {len(line.asked)} times in one round"
    count, oldest = paying.store.open_commits()
    assert count == 2 and oldest is not None, (count, oldest)
    assert repeat(paying, quiet=3600) == [], "a record just touched is left alone"
    line.lose = None
    got = sorted(repeat(paying))
    assert got == ["hc-s1", "hc-s2"], (got, A.record("hc-s1"), A.record("hc-s2"))
    assert A.balance(PAYER) == (Decimal("90"), Decimal("0")), A.balance(PAYER)
    assert B.balance(PAYEE)[0] + B.balance(FEES)[0] == Decimal("10"), (B.balance(PAYEE), B.balance(FEES))


def test_the_gauges_say_what_is_open():
    line, paying = stand()
    line.lose = "request"
    send(paying, "hc-g")
    with A.engine.begin() as c:
        c.execute(text("UPDATE cross_teg_transfers SET initiated_at = now() - interval '10 minutes'"))
    sweeper = sw.CrossTegSweeper(paying)
    sweeper._snapshot_open_commits()
    count = sw.OPEN_COMMITS.labels(teg_id=PAYING)._value.get()
    age = sw.OLDEST_OPEN_COMMIT_AGE.labels(teg_id=PAYING)._value.get()
    assert count == 1 and 590 < age < 700, (count, age)
    told = []

    async def keep(event_type, aggregate_id, data):
        told.append((event_type, aggregate_id, data["resolution"]))
    sweeper._emit_audit_event = keep
    line.lose = None
    with A.engine.begin() as c:
        c.execute(text("UPDATE cross_teg_transfers SET updated_at = now() - interval '1 minute'"))
    assert asyncio.run(sweeper._repeat_once()) == 1
    assert told == [("CrossTEGCoordinationCommitResumed", PAYER, "confirmed_by_paid_teg")], told
    sweeper._snapshot_open_commits()
    assert sw.OPEN_COMMITS.labels(teg_id=PAYING)._value.get() == 0
    assert sw.OLDEST_OPEN_COMMIT_AGE.labels(teg_id=PAYING)._value.get() == 0
    whole("hc-g")


def test_what_this_release_finishes_does_not_drop_an_older_open_record():
    line, paying = stand()
    line.lose = "request"
    send(paying, "hc-first", "4")
    line.lose = None
    assert send(paying, "hc-later", "6").success        # the first "done" record of this ledger is younger than the open one
    assert repeat(A.worker(line)) == ["hc-first"]
    assert A.record("hc-first") == ("completed", "done"), A.record("hc-first")


def _record(tid, status, initiated, phase="commit", amount="10", locked=False):
    with A.sessions() as s:
        s.add(CrossTEGTransfer(
            transfer_id=tid, correlation_id=tid, source_teg_id=PAYING, source_registry_id="registry-a", source_agent_id=PAYER,
            target_teg_id=PAID, target_registry_id="registry-b", target_agent_id=PAYEE, amount=Decimal(amount), status=status,
            role="source", phase=phase, initiated_at=initiated, expires_at=initiated + timedelta(minutes=2),
            updated_at=initiated, lock_transaction_id=tid if locked else None))   # the mark of the lock it set
        s.commit()


def test_a_record_older_than_the_first_done_one_is_not_asked():
    line, paying = stand()
    now = datetime.now(timezone.utc)
    _record("hc-old", S.COMPLETED, now - timedelta(days=30))
    _record("hc-first-done", S.COMPLETED, now - timedelta(days=7), phase="done")
    assert repeat(paying) == [] and line.asked == [], line.asked
    assert paying.store.open_commits() == (0, None)
    assert asyncio.run(paying.confirm("hc-old")) is True, "a finished transfer of an earlier release counts as finished"
    assert line.asked == [], line.asked


def test_a_record_decided_without_its_debit_gets_the_debit_and_then_the_credit():
    line, paying = stand()
    # what an earlier release could leave: prepared over there, the lock here, decided, the debit not written
    asyncio.run(line.prepare_transfer("hc-v", {
        "source_teg_id": PAYING, "source_registry_id": "registry-a", "source_agent_id": PAYER, "target_agent_id": PAYEE,
        "amount": "10", "currency": "TEG", "correlation_id": "hc-v", "memo": None,
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=120)).isoformat()}, "t"))
    with A.engine.begin() as c:
        c.execute(text("UPDATE agent_teg_profiles SET locked_balance = 10 WHERE agent_id = :a"), {"a": PAYER})
    _record("hc-v", S.COMMITTED, datetime.now(timezone.utc) - timedelta(minutes=10), locked=True)
    assert repeat(paying) == ["hc-v"]
    whole("hc-v")


def test_a_decided_transfer_is_never_undone():
    line, paying = stand()
    with A.engine.begin() as c:
        c.execute(text("UPDATE agent_teg_profiles SET locked_balance = 10 WHERE agent_id = :a"), {"a": PAYER})
    _record("hc-d", S.COMMITTED, datetime.now(timezone.utc) - timedelta(minutes=10), locked=True)
    stats = asyncio.run(paying.sweep_expired_coordinations())
    assert (stats["checked"], stats["aborted"]) == (0, 0), stats
    asyncio.run(paying.protocol._compensate_transfer("hc-d", PAYER, Decimal("10"), "test"))
    paying.store.mark_failed("hc-d", "test")
    paying.active_coordinations["hc-d"] = {"decision": "commit", "request": request("hc-d"), "participants": {
        PAYING: {"status": "prepared"}, PAID: {"status": "prepared"}}}
    asyncio.run(paying._abort_coordination("hc-d", "test"))
    assert line.aborted == [], "the paid ledger was told to abort a decided transfer"
    assert A.record("hc-d") == ("committed", "commit"), A.record("hc-d")
    assert A.balance(PAYER) == (Decimal("100"), Decimal("10")), f"the decided transfer's lock went: {A.balance(PAYER)}"


def test_prepared_is_said_only_when_the_paid_ledger_stored_it():
    line, paying = stand()

    def cannot(*a, **kw):
        raise RuntimeError("the database went away")
    line.paid.store.save_target_coordination = cannot
    res = send(paying, "hc-p")
    assert (res.success, res.error_code) == (False, "REMOTE_PREPARE_FAILED"), (res.error_code, res.message)
    assert line.asked == [], "asked to commit what it had not stored"
    assert A.balance(PAYER) == (Decimal("100"), Decimal("0")) and B.balance(PAYEE)[0] == 0
    assert A.record("hc-p")[1] == "abort", A.record("hc-p")


def test_the_same_transfer_asked_again_is_finished_before_it_is_called_completed():
    line, paying = stand()
    line.lose = "request"
    send(paying, "hc-again")
    res = send(paying, "hc-again")
    assert (res.success, res.error_code, res.message) == (False, "PARTIAL_COMMIT", NOT_CONFIRMED), (res.error_code, res.message)
    open_after("hc-again", credited=False)
    line.lose = None
    res = send(paying, "hc-again")
    assert res.success, res.message
    whole("hc-again")


TESTS = [
    test_control_a_transfer_over_a_whole_line,
    test_the_commit_request_is_lost,
    test_the_answer_is_lost,
    test_the_paying_process_ends_after_the_decision,
    test_the_paying_process_ends_after_the_credit,
    test_two_repeats_at_the_same_moment_book_once,
    test_a_paid_ledger_that_is_silent_keeps_the_record_open_and_is_asked_once_a_round,
    test_the_gauges_say_what_is_open,
    test_what_this_release_finishes_does_not_drop_an_older_open_record,
    test_a_record_older_than_the_first_done_one_is_not_asked,
    test_a_record_decided_without_its_debit_gets_the_debit_and_then_the_credit,
    test_a_decided_transfer_is_never_undone,
    test_prepared_is_said_only_when_the_paid_ledger_stored_it,
    test_the_same_transfer_asked_again_is_finished_before_it_is_called_completed,
]


def _alarm(signum, frame):
    raise TimeoutError("the scenario did not end")


if __name__ == "__main__":
    _make_paid_database()
    B = Ledger(PAID, _URL.set(database=_PAID_DB))
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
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
