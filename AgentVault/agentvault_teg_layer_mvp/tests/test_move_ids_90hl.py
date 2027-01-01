"""V0690 90-HL: a move under the caller's own transaction id, and the question that closes an id.

The ledger's own routes on a real Postgres, two connections where two things happen at once.

  once       a repeat under an id is answered from the row, also after the sender was suspended; no unit moves twice
  other      another move under the id is refused; so is an id that is no canonical uuid; the rest of the batch moves
  twin       the same id twice in one batch is one move
  asked      the question first: the id is closed, a later batch refuses that item and moves its neighbours
             the batch first: the question says `moved` with the row
  between    the question while the batch stands between INSERT and commit waits, then says what the commit made true;
             after a rollback it closes the id
  meanwhile  an id closed after the batch read it: the batch is checked again and only that item is refused
  pending    a `pending` row under an asked id is `open` and nothing is written
  one row    the single route writes its row in the transaction that moves: a short balance or a process that ends leaves
             nothing under the id, and the next try pays; two at the same moment are one move
  announced  in the ledger as it boots (the service that announces each move): a move under an id is announced once, also
             when its commit's answer was lost, and also when a twin ran through between our failure and our read
  lost       the ledger's own COMMIT is sent and its answer is lost: no answer reads as "nothing moved" for units that moved.
             The list asks itself (moved, never, or 503); the single route answers from the row or 503, its key free again

Run: python tests/test_move_ids_90hl.py   (inside a container with the TEG deps and DATABASE_URL of a throwaway database)
"""
import asyncio
import os
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg2
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

import tests.test_decided_move_is_carried_out_89hc as hc
import src.teg_core_service.transfer_service_enhanced as tse
from src.teg_core_service.api.v1 import endpoints_token as route
from src.teg_core_service.api.v1.schemas import (BulkTransferItem, BulkTransferRequest, TokenTransferRequest,
                                                 TransferOutcomeRequest)
from src.teg_core_service.core import move_ids
from src.teg_core_service.core.error_handling import TEGException
from src.teg_core_service.database import crud
from src.teg_core_service.database.models import AgentTEGProfile, TEGTransaction, TransactionStatus

A_, B_, C_ = "did:theprotocol:a", "did:theprotocol:b", "did:theprotocol:c"


def stand():
    hc.A.fresh(**{A_: "100", B_: "50"})


def new_id() -> str:
    return str(uuid.uuid4())


def item(tid=None, sender=A_, receiver=B_, amount="10", fee="0"):
    return BulkTransferItem(sender_agent_id=sender, receiver_agent_id=receiver, amount=amount, fee_amount=fee, transaction_id=tid)


def bulk(*items, db=None):
    session = db or hc.A.sessions()
    try:
        return asyncio.run(route.bulk_transfer_tokens(BulkTransferRequest(transfers=list(items)), True, session)).results
    finally:
        session.close()


def ask(tid, close=True, sender=A_, receiver=B_, amount="10", fee="0"):
    session = hc.A.sessions()
    try:
        return route.transfer_outcome(TransferOutcomeRequest(transaction_id=tid, sender_agent_id=sender, receiver_agent_id=receiver,
                                                             amount=Decimal(amount), fee_amount=Decimal(fee), close=close),
                                      True, session)
    finally:
        session.close()


def single(tid, key=None, sender=A_, receiver=B_, amount="10", fee="0"):
    session = hc.A.sessions()
    try:
        return asyncio.run(route.transfer_tokens(TokenTransferRequest(receiver_agent_id=receiver, amount=Decimal(amount),
                                                                      fee_amount=Decimal(fee), transaction_id=tid),
                                                 sender, key, session))
    finally:
        session.close()


def held(agent) -> Decimal:
    return hc.A.balance(agent)[0]


def rows(tid=None):
    with hc.A.sessions() as s:
        q = s.query(TEGTransaction)
        if tid:
            q = q.filter(TEGTransaction.transaction_id == tid)
        return [(r.transaction_id, getattr(r.status, "value", r.status), r.error_message) for r in q]


def amounts():
    return held(A_), held(B_)


def put_row(tid, status, age_seconds=0, amount="10"):
    with hc.A.sessions() as s:
        s.add(TEGTransaction(transaction_id=tid, sender_agent_id=A_, receiver_agent_id=B_, amount=Decimal(amount),
                             fee_amount=Decimal("0"), transaction_type="transfer", status=status,
                             timestamp=datetime.now(timezone.utc) - timedelta(seconds=age_seconds)))
        s.commit()


def suspend(agent):
    with hc.A.sessions() as s:
        s.get(AgentTEGProfile, agent).account_status = "suspended"
        s.commit()


# ---------------------------------------------------------------------------------------------------------------- once

def test_without_an_id_nothing_changes():
    stand()
    one, two = bulk(item(), item())
    assert (one.status, two.status) == ("completed", "completed") and one.transaction_id != two.transaction_id
    assert one.replayed is None and amounts() == (Decimal("80"), Decimal("70"))


def test_a_repeat_is_answered_from_the_row_whatever_the_account_is_now():
    stand()
    tid = new_id()
    first = bulk(item(tid))[0]
    suspend(A_)
    again = bulk(item(tid))[0]
    assert (first.status, first.transaction_id, first.replayed) == ("completed", tid, None), first
    assert (again.status, again.transaction_id, again.replayed) == ("completed", tid, True), again
    assert Decimal(again.amount) == 10 and Decimal(again.new_sender_balance) == 90 and amounts() == (Decimal("90"), Decimal("60"))
    assert bulk(item(new_id()))[0].status == "failed" and amounts() == (Decimal("90"), Decimal("60")), "control: a new move is refused"


def test_another_move_under_the_id_and_a_word_that_is_no_uuid_are_refused_alone():
    stand()
    tid = new_id()
    bulk(item(tid))
    said = bulk(item(tid, amount="11"), item(tid, receiver=C_), item(tid, fee="1"), item("not-a-uuid"), item(tid.upper()), item())
    assert [r.status for r in said] == ["failed"] * 5 + ["completed"], [(r.status, r.error) for r in said]
    assert all(r.error.startswith("IDEM_002:") for r in said[:3]) and all("canonical uuid" in r.error for r in said[3:5]), said
    assert amounts() == (Decimal("80"), Decimal("70"))


def test_the_same_id_twice_in_one_batch_is_one_move():
    stand()
    tid = new_id()
    one, two, three = bulk(item(tid), item(tid), item(tid, amount="2"))
    assert (one.status, two.status, two.replayed, two.transaction_id) == ("completed", "completed", True, tid), (one, two)
    assert three.status == "failed" and three.error.startswith("IDEM_002:"), three
    assert amounts() == (Decimal("90"), Decimal("60")) and len(rows(tid)) == 1
    poor = new_id()
    one, two = bulk(item(poor, amount="1000"), item(poor, amount="1000"))
    assert (one.status, two.status) == ("failed", "failed") and one.error == two.error and rows(poor) == []


# --------------------------------------------------------------------------------------------------------------- asked

def test_the_question_first_closes_the_id_and_the_batch_moves_the_others():
    stand()
    tid = new_id()
    assert ask(tid, close=False).outcome == "none" and rows() == []
    said = ask(tid)
    assert (said.outcome, said.status) == ("never", "failed") and amounts() == (Decimal("100"), Decimal("50"))
    assert rows(tid) == [(tid, "failed", move_ids.CLOSED_MESSAGE)]
    closed, other = bulk(item(tid), item(amount="1"))
    assert closed.status == "failed" and closed.error.startswith("move_id_closed:"), closed
    assert other.status == "completed" and amounts() == (Decimal("99"), Decimal("51"))
    assert ask(tid).outcome == "never" and ask(tid, amount="11").outcome == "other_move"


def test_the_batch_first_and_the_question_says_moved_with_the_row():
    stand()
    tid = new_id()
    bulk(item(tid, fee="0"))
    said = ask(tid)
    assert (said.outcome, said.status, said.amount, said.sender_agent_id) == ("moved", "completed", Decimal("10"), A_), said
    assert ask(tid, amount="11").outcome == "other_move" and ask(tid, fee="1").outcome == "other_move"
    assert amounts() == (Decimal("90"), Decimal("60")) and len(rows()) == 1


def _batch_held_before_its_commit(tid, ends):
    """A batch with `tid` in one thread, held between its INSERT and its commit; the question in another."""
    inside, go, out = threading.Event(), threading.Event(), {}
    session = hc.A.sessions()
    real = session.commit

    def commit():
        inside.set()
        assert go.wait(20)
        if ends == "rollback":
            raise RuntimeError("the database is gone at the commit")
        real()

    session.commit = commit
    sending = threading.Thread(target=lambda: out.__setitem__("batch", bulk(item(tid), item(amount="1"), db=session)))
    sending.start()
    assert inside.wait(20)
    asking = threading.Thread(target=lambda: out.__setitem__("said", ask(tid)))
    asking.start()
    asking.join(1.5)
    out["waited"] = asking.is_alive()
    go.set()
    sending.join(20)
    asking.join(20)
    return out


def test_the_question_waits_for_a_batch_at_its_commit_and_writes_nothing():
    stand()
    tid = new_id()
    out = _batch_held_before_its_commit(tid, "commit")
    assert out["waited"], "the question answered before the batch ended"
    assert [r.status for r in out["batch"]] == ["completed", "completed"] and out["said"].outcome == "moved", out
    assert rows(tid) == [(tid, "completed", None)] and amounts() == (Decimal("89"), Decimal("61"))


def test_after_a_rollback_the_waiting_question_closes_the_id():
    stand()
    tid = new_id()
    out = _batch_held_before_its_commit(tid, "rollback")
    assert out["waited"], "the question answered before the batch ended"
    assert [r.status for r in out["batch"]] == ["failed", "failed"] and out["said"].outcome == "never", out
    assert rows() == [(tid, "failed", move_ids.CLOSED_MESSAGE)] and amounts() == (Decimal("100"), Decimal("50"))


def test_an_id_closed_after_the_batch_read_it_refuses_that_item_alone():
    stand()
    tid = new_id()
    real = route.lock_profiles

    def closed_meanwhile(db, ids):
        route.lock_profiles = real
        assert ask(tid).outcome == "never"
        return real(db, ids)

    route.lock_profiles = closed_meanwhile
    try:
        closed, other = bulk(item(tid), item(amount="1"))
    finally:
        route.lock_profiles = real
    assert closed.status == "failed" and closed.error.startswith("move_id_closed:"), closed
    assert other.status == "completed", other
    assert amounts() == (Decimal("99"), Decimal("51")) and rows(tid) == [(tid, "failed", move_ids.CLOSED_MESSAGE)]


# ------------------------------------------------------------------------------------------------------------- pending

def test_a_pending_row_under_an_asked_id_is_open_and_nothing_is_written():
    stand()
    young, old = new_id(), new_id()
    put_row(young, TransactionStatus.PENDING)
    put_row(old, TransactionStatus.PENDING, age_seconds=600)
    assert [ask(young).outcome, ask(old).outcome] == ["open", "open"]
    one, two = bulk(item(young), item(old))
    assert one.error.startswith("IDEM_002:") and two.error.startswith("IDEM_002:"), (one.error, two.error)
    assert {r[1] for r in rows()} == {"pending"} and amounts() == (Decimal("100"), Decimal("50"))


# ------------------------------------------------------------------------------------------------------------- the single route

def refused(status, start, **how):
    try:
        single(**how)
        raise AssertionError("it went through")
    except TEGException as e:
        assert e.status_code == status and e.message.startswith(start), (e.status_code, e.message)


def test_the_single_route_books_under_the_id_and_answers_a_repeat():
    stand()
    tid = new_id()
    first = single(tid, key="k1")
    again = single(tid, key="k2")
    assert (first.transaction_id, first.replayed, again.transaction_id, again.replayed) == (tid, None, tid, True), (first, again)
    assert amounts() == (Decimal("90"), Decimal("60")) and rows() == [(tid, "completed", None)]
    refused(409, "IDEM_002:", tid=tid, key="k3", amount="11")
    closed = new_id()
    assert ask(closed).outcome == "never"
    refused(409, "move_id_closed:", tid=closed, key="k4")
    assert amounts() == (Decimal("90"), Decimal("60"))
    assert single(None).transaction_id != tid and amounts() == (Decimal("80"), Decimal("70")), "without an id as before"


def test_a_short_balance_leaves_nothing_under_the_id():
    stand()
    tid = new_id()
    refused(400, "Insufficient", tid=tid, key="k1", amount="150")
    assert rows() == [] and ask(tid, close=False).outcome == "none"
    # the price was lowered in between. The KEY refuses another amount for its 24 hours, as it did before ids; the id is free
    refused(409, "Idempotency key already used", tid=tid, key="k1", amount="90")
    again = single(tid, amount="90")                     # without that key, or once it has expired: the new price, once
    assert (again.transaction_id, again.replayed) == (tid, None) and amounts() == (Decimal("10"), Decimal("140"))
    other = new_id()
    refused(400, "Insufficient", tid=other, key="k2", amount="20")
    bulk(item(sender=B_, receiver=A_, amount="50"))     # the top-up
    assert single(other, key="k2", amount="20").replayed is None and amounts() == (Decimal("40"), Decimal("110"))


def test_a_process_that_ends_before_its_commit_leaves_nothing_under_the_id():
    stand()
    tid = new_id()
    session = hc.A.sessions()
    real = session.commit

    def ends():     # at the commit that moves the balances, whatever was committed before it
        if any(isinstance(o, AgentTEGProfile) for o in session.dirty):
            raise hc.Ended()
        real()

    session.commit = ends
    try:
        asyncio.run(route.transfer_tokens(TokenTransferRequest(receiver_agent_id=B_, amount=Decimal("10"), fee_amount=Decimal("0"),
                                                               transaction_id=tid), A_, None, session))
        raise AssertionError("the process did not end")
    except hc.Ended:
        pass
    finally:
        session.close()
    assert rows() == [] and amounts() == (Decimal("100"), Decimal("50"))
    assert single(tid).replayed is None and amounts() == (Decimal("90"), Decimal("60"))


def _two_at_once(tid, second_amount):
    """The first is held at its commit, its row written; the second comes then."""
    inside, go, out = threading.Event(), threading.Event(), {}
    session = hc.A.sessions()
    real = session.commit

    def commit():
        inside.set()
        assert go.wait(20)
        real()

    session.commit = commit

    def first():
        try:
            out["first"] = asyncio.run(route.transfer_tokens(TokenTransferRequest(
                receiver_agent_id=B_, amount=Decimal("10"), fee_amount=Decimal("0"), transaction_id=tid), A_, None, session))
        finally:
            session.close()

    def second():
        try:
            out["second"] = single(tid, amount=second_amount)
        except TEGException as e:
            out["second"] = e

    one = threading.Thread(target=first)
    one.start()
    assert inside.wait(20)
    two = threading.Thread(target=second)
    two.start()
    two.join(1.5)
    out["waited"] = two.is_alive()
    go.set()
    one.join(20)
    two.join(20)
    return out


def test_two_at_the_same_moment_are_one_move_and_the_other_is_answered_from_the_row():
    stand()
    tid = new_id()
    out = _two_at_once(tid, "10")
    assert out["waited"] and (out["first"].replayed, out["second"].replayed, out["second"].transaction_id) == (None, True, tid), out
    assert amounts() == (Decimal("90"), Decimal("60")) and rows() == [(tid, "completed", None)]


def test_two_at_the_same_moment_with_another_amount_the_second_is_not_told_it_paid():
    stand()
    tid = new_id()
    out = _two_at_once(tid, "11")
    said = out["second"]
    assert out["waited"] and isinstance(said, TEGException), out
    assert said.status_code == 409 and said.message.startswith("IDEM_002:"), (said.status_code, said.message)
    assert amounts() == (Decimal("90"), Decimal("60")) and rows() == [(tid, "completed", None)]


def test_a_changed_fee_rate_is_answered_from_the_row_with_the_rows_fee():
    stand()
    tid = new_id()
    first = single(tid, fee="1")
    again = single(tid, fee="2")
    assert (first.fee_amount, again.fee_amount, again.replayed) == (Decimal("1"), Decimal("1"), True), (first, again)
    assert held(A_) == Decimal("89") and held(B_) == Decimal("60") and len(rows()) == 1


# ------------------------------------------------------------------------------------------------------------ announced

def booted(body):
    """The ledger as it runs: every module's TransferService is the one that announces a move (event_store_integration does it
    at boot). `body` gets the list of the announced transaction ids."""
    original, emit, told = crud.TransferService, tse._emit_transfer_event, []
    tse._emit_transfer_event = lambda **kw: told.append(kw["transaction_id"])
    tse.patch_transfer_service()
    try:
        assert route.TransferService is tse.EnhancedTransferService
        return body(told)
    finally:
        tse._emit_transfer_event = emit
        for m in list(sys.modules.values()):
            if getattr(m, "TransferService", None) is tse.EnhancedTransferService:
                setattr(m, "TransferService", original)


def single_on(session, tid):
    try:
        return asyncio.run(route.transfer_tokens(TokenTransferRequest(receiver_agent_id=B_, amount=Decimal("10"),
                                                                      fee_amount=Decimal("0"), transaction_id=tid), A_, None, session))
    finally:
        session.close()


def test_the_booted_ledger_books_under_the_id_and_announces_it_once():
    stand()
    tid = new_id()

    def body(told):
        first, again = single(tid), single(tid)
        assert (first.transaction_id, first.replayed, again.replayed) == (tid, None, True), (first, again)
        assert told == [tid] and amounts() == (Decimal("90"), Decimal("60")), (told, amounts())
    booted(body)


def test_a_commit_whose_answer_was_lost_is_answered_and_announced_once():
    stand()
    tid = new_id()
    session = hc.A.sessions()
    real = session.commit

    def lost():
        moving = any(isinstance(o, AgentTEGProfile) for o in session.dirty)
        real()
        if moving:
            raise OSError("the connection was lost after the commit")

    session.commit = lost

    def body(told):
        answer = single_on(session, tid)
        assert (answer.transaction_id, answer.replayed) == (tid, None), answer
        assert told == [tid] and amounts() == (Decimal("90"), Decimal("60")), (told, amounts())
    booted(body)


def test_a_twin_that_ran_through_after_our_failure_is_not_announced_again():
    """Our commit fails for real; before the failure branch reads, the same id and move runs through. Its row is the answer, a
    replay, and only it announces."""
    stand()
    tid = new_id()
    session = hc.A.sessions()
    real_commit, real_rollback = session.commit, session.rollback
    failed, twin = [], []

    def commit():
        if any(isinstance(o, AgentTEGProfile) for o in session.dirty):
            failed.append(True)
            raise OSError("the connection was lost at the commit")
        real_commit()

    def rollback():
        real_rollback()
        if failed and not twin:
            other = threading.Thread(target=lambda: twin.append(single(tid)))
            other.start()
            other.join(30)

    session.commit, session.rollback = commit, rollback

    def body(told):
        answer = single_on(session, tid)
        assert twin and twin[0].replayed is None, ("the twin did not run", twin)
        assert (answer.transaction_id, answer.replayed) == (tid, True), answer
        assert told == [tid] and amounts() == (Decimal("90"), Decimal("60")), (told, amounts())
    booted(body)


# ---------------------------------------------------------------------------------------------------------- answer lost

GONE = OperationalError("select", {}, Exception("server closed the connection unexpectedly"))


@event.listens_for(Session, "after_flush")
def _balances_written(session, context):
    if any(isinstance(o, AgentTEGProfile) for o in session.dirty):
        session.info["balances_written"] = True


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _transaction_over(session):
    session.info.pop("balances_written", None)


def moving(session) -> bool:
    """The commit that moves balances, and not the key's or the profile's before it. They may be written already when it
    comes: note_booking reads the key's record under its lock, which writes what the session holds first (92-CN)."""
    return bool(session.info.get("balances_written")) or any(isinstance(o, AgentTEGProfile) for o in session.dirty)


def lost_at_commit(session, done: bool, then=None):
    """The COMMIT of the first move is sent and its answer never comes: `done` says whether the server had carried it out.
    `then` runs right after."""
    dialect, real, lost_once = session.get_bind().dialect, session.commit, []

    def lost(connection):
        del dialect.do_commit
        if done:
            connection.commit()
        else:
            connection.rollback()
        if then:
            then()
        raise psycopg2.OperationalError("server closed the connection unexpectedly")

    def commit():
        if moving(session) and not lost_once:
            lost_once.append(True)
            dialect.do_commit = lost
        real()

    session.commit = commit
    return session


class Replaced:
    """While this function cannot answer."""

    def __init__(self, owner, name, gone=GONE):
        self.owner, self.name, self.gone = owner, name, gone

    def __enter__(self):
        self.real = self.owner.__dict__[self.name]

        def gone(*a, **kw):
            raise self.gone
        setattr(self.owner, self.name, staticmethod(gone) if isinstance(self.real, staticmethod) else gone)

    def __exit__(self, *exc):
        setattr(self.owner, self.name, self.real)


def said(call):
    """(HTTP status, answer or message) as a caller sees it."""
    try:
        return 200, call()
    except TEGException as e:
        return e.status_code, e.message


def on(session, tid, key=None):
    try:
        return asyncio.run(route.transfer_tokens(TokenTransferRequest(receiver_agent_id=B_, amount=Decimal("10"),
                                                                      fee_amount=Decimal("0"), transaction_id=tid), A_, key, session))
    finally:
        session.close()


ONCE = (Decimal("90"), Decimal("60"))


def test_a_move_whose_balance_cannot_be_read_after_is_not_known_and_the_key_is_free():
    stand()
    tid = new_id()
    with Replaced(crud.AgentCRUD, "get_balance"):
        status, message = said(lambda: single(tid, key="k-made"))
    assert status == 503 and message.startswith("move_id_unknown:") and amounts() == ONCE, (status, message, amounts())
    status, again = said(lambda: single(tid, key="k-made"))
    assert (status, again.replayed, again.transaction_id) == (200, True, tid) and amounts() == ONCE, (status, again)


def test_a_commit_carried_out_whose_row_cannot_be_looked_up_is_not_known():
    stand()
    tid = new_id()
    unreadable = [Replaced(crud.TransactionCRUD, "get_by_id"), Replaced(move_ids, "row_of")]
    installed = []

    def gone_from_now():
        for r in unreadable:
            r.__enter__()
            installed.append(r)

    try:
        status, message = said(lambda: on(lost_at_commit(hc.A.sessions(), done=True, then=gone_from_now), tid, key="k-lost"))
    finally:
        for r in installed:
            r.__exit__()
    assert status == 503 and message.startswith("move_id_unknown:") and amounts() == ONCE, (status, message)
    status, again = said(lambda: single(tid, key="k-lost"))
    assert (status, again.replayed, again.transaction_id) == (200, True, tid) and amounts() == ONCE, (status, again)


def test_a_commit_that_was_not_carried_out_is_not_known_either_and_the_same_request_pays_once():
    stand()
    tid = new_id()
    status, message = said(lambda: on(lost_at_commit(hc.A.sessions(), done=False), tid, key="k-not"))
    assert status == 503 and message.startswith("move_id_unknown:"), (status, message)
    assert rows() == [] and amounts() == (Decimal("100"), Decimal("50"))
    status, again = said(lambda: single(tid, key="k-not"))
    assert (status, again.replayed) == (200, None) and amounts() == ONCE, (status, again)


def test_the_database_gone_right_after_the_commit_is_not_read_as_nothing_moved():
    """In the ledger as it boots: the announcing service reads the row it was given, and that read fails."""
    stand()
    tid = new_id()
    session = hc.A.sessions()
    dialect, real = session.get_bind().dialect, session.commit

    def gone(*a, **kw):
        raise psycopg2.OperationalError("server closed the connection unexpectedly")

    def commit():
        is_move = moving(session)
        real()
        if is_move:
            dialect.do_execute = gone

    session.commit = commit

    def body(told):
        try:
            return said(lambda: on(session, tid))
        finally:
            dialect.__dict__.pop("do_execute", None)

    status, message = booted(body)
    assert amounts() == ONCE, amounts()
    assert status in (200, 503), ("moved, and the caller reads", status, message)


def test_a_batch_whose_commit_was_carried_out_says_completed_for_every_item():
    stand()
    tid = new_id()
    got = bulk(item(tid), item(), db=lost_at_commit(hc.A.sessions(), done=True))
    assert [(r.status, r.error) for r in got] == [("completed", None)] * 2 and got[0].transaction_id == tid, got
    assert amounts() == (Decimal("80"), Decimal("70")) and len(rows()) == 2


def test_a_batch_whose_commit_was_not_carried_out_says_failed_and_its_id_is_closed():
    stand()
    tid = new_id()
    got = bulk(item(tid), item(), db=lost_at_commit(hc.A.sessions(), done=False))
    assert [r.status for r in got] == ["failed"] * 2 and got[0].error.startswith("Bulk commit failed"), got
    assert amounts() == (Decimal("100"), Decimal("50")) and rows(tid) == [(tid, "failed", move_ids.CLOSED_MESSAGE)]


def test_a_batch_that_cannot_be_asked_about_answers_503_and_never_failed():
    for done in (True, False):
        stand()
        tid = new_id()
        with Replaced(move_ids, "outcome"):
            status, message = said(lambda: bulk(item(tid), db=lost_at_commit(hc.A.sessions(), done=done)))
        assert status == 503 and message.startswith("move_id_unknown:"), (done, status, message)


class StillRunning:
    """The route's session when its connection is reported lost while the server is still carrying the COMMIT out: the old
    one goes on in a thread of its own, everything after goes over a new one."""

    def __init__(self):
        self.first = self.now = hc.A.sessions()
        self.server = None

    def __getattr__(self, name):
        return getattr(self.now, name)

    def commit(self):
        if self.server is None and moving(self.now):
            self.server = threading.Thread(target=self.first.commit)
            self.server.start()
            time.sleep(0.5)
            self.now = hc.A.sessions()
            raise OSError("the connection was lost while the commit was running")
        self.now.commit()


def slow_commit(seconds: int):
    """The COMMIT of a completed row takes this long: a check that waits for the end of the transaction."""
    with hc.A.sessions() as s:
        s.execute(text("CREATE OR REPLACE FUNCTION hl_slow() RETURNS trigger AS "
                       f"$$ BEGIN PERFORM pg_sleep({seconds}); RETURN NEW; END $$ LANGUAGE plpgsql"))
        s.execute(text("CREATE CONSTRAINT TRIGGER hl_slow AFTER INSERT ON teg_transactions DEFERRABLE INITIALLY DEFERRED "
                       "FOR EACH ROW WHEN (NEW.status::text ILIKE 'completed') EXECUTE FUNCTION hl_slow()"))
        s.commit()


def test_the_question_waits_for_a_commit_that_is_still_running_and_says_moved():
    stand()
    tid = new_id()
    slow_commit(2)
    session = StillRunning()
    try:
        began = time.monotonic()
        got = bulk(item(tid), db=session)
        took = time.monotonic() - began
    finally:
        session.server.join(20)
        with hc.A.sessions() as s:
            s.execute(text("DROP TRIGGER hl_slow ON teg_transactions"))
            s.commit()
    assert [(r.status, r.transaction_id) for r in got] == [("completed", tid)] and took >= 1.5, (got, took)
    assert amounts() == ONCE and rows(tid) == [(tid, "completed", None)]


def test_a_twin_that_took_an_id_of_a_batch_that_did_not_move_leaves_the_other_items_to_move():
    stand()
    tid = new_id()
    twin = []

    def meanwhile():
        other = threading.Thread(target=lambda: twin.extend(bulk(item(tid))))
        other.start()
        other.join(30)

    session = hc.A.sessions()
    real_rollback, failed = session.rollback, []

    def rollback():
        real_rollback()
        if failed and not twin:
            meanwhile()

    session.rollback = rollback
    got = bulk(item(tid), item(), db=lost_at_commit(session, done=False, then=lambda: failed.append(True)))
    assert [(r.status, r.replayed) for r in got] == [("completed", True), ("completed", None)], (
        [(r.status, r.replayed, r.error) for r in got], [(r.status, r.replayed, r.error) for r in twin], len(rows()), amounts())
    assert amounts() == (Decimal("80"), Decimal("70")) and len(rows()) == 2


TESTS = [
    test_without_an_id_nothing_changes,
    test_a_repeat_is_answered_from_the_row_whatever_the_account_is_now,
    test_another_move_under_the_id_and_a_word_that_is_no_uuid_are_refused_alone,
    test_the_same_id_twice_in_one_batch_is_one_move,
    test_the_question_first_closes_the_id_and_the_batch_moves_the_others,
    test_the_batch_first_and_the_question_says_moved_with_the_row,
    test_the_question_waits_for_a_batch_at_its_commit_and_writes_nothing,
    test_after_a_rollback_the_waiting_question_closes_the_id,
    test_an_id_closed_after_the_batch_read_it_refuses_that_item_alone,
    test_a_pending_row_under_an_asked_id_is_open_and_nothing_is_written,
    test_the_single_route_books_under_the_id_and_answers_a_repeat,
    test_a_short_balance_leaves_nothing_under_the_id,
    test_a_process_that_ends_before_its_commit_leaves_nothing_under_the_id,
    test_two_at_the_same_moment_are_one_move_and_the_other_is_answered_from_the_row,
    test_two_at_the_same_moment_with_another_amount_the_second_is_not_told_it_paid,
    test_a_changed_fee_rate_is_answered_from_the_row_with_the_rows_fee,
    test_the_booted_ledger_books_under_the_id_and_announces_it_once,
    test_a_commit_whose_answer_was_lost_is_answered_and_announced_once,
    test_a_twin_that_ran_through_after_our_failure_is_not_announced_again,
    test_a_move_whose_balance_cannot_be_read_after_is_not_known_and_the_key_is_free,
    test_a_commit_carried_out_whose_row_cannot_be_looked_up_is_not_known,
    test_a_commit_that_was_not_carried_out_is_not_known_either_and_the_same_request_pays_once,
    test_the_database_gone_right_after_the_commit_is_not_read_as_nothing_moved,
    test_a_batch_whose_commit_was_carried_out_says_completed_for_every_item,
    test_a_batch_whose_commit_was_not_carried_out_says_failed_and_its_id_is_closed,
    test_a_batch_that_cannot_be_asked_about_answers_503_and_never_failed,
    test_the_question_waits_for_a_commit_that_is_still_running_and_says_moved,
    test_a_twin_that_took_an_id_of_a_batch_that_did_not_move_leaves_the_other_items_to_move,
]


def _alarm(signum, frame):
    raise TimeoutError("the scenario did not end")


if __name__ == "__main__":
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
