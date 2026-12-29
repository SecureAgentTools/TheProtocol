"""V0690 90-HS: a decided two-phase transfer that the paid ledger will never credit goes back to its payer, on that ledger's word.

Two ledgers on a real Postgres, as in test_decided_move_is_carried_out_89hc (its Ledger, its line and its checks). The
line asks the paid ledger through that ledger's own route, with the paying ledger's certificate.

  never      the paid side ends its record, the units go back to the payer once, the record is asked no more, and the
             journal's transfer entries of that move add up to nothing
  holds      a commit or a prepare that arrives after "never" books nothing
  who        only the ledger that prepared the transfer is answered, also when it is no partner any more; a record of an
             older release by the partner entry or the operator's name; never the shared key
  arrived    a paid side that had credited says so, also in the older releases' form; where it cannot tell it says so
  silent     no answer, no such route, an answer about another transfer or under another name: nothing changes
  rebuilt    a paid ledger that lost the record says "never"; a partner gets a kept word, anyone else gets no row
  twice      pressed again the same answer, pressed twice at once one end
  one lock   the word "never" takes turns with the credit and with the prepare
  final      a returned transfer is not sent again under its id, by either lane
  earlier    a record decided without its debit releases its lock only

Run: python tests/test_a_refused_move_goes_back_90hs.py   (inside a container with the TEG deps)
"""
import asyncio
import importlib.util
import logging
import os
import signal
import sys
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

import tests.test_decided_move_is_carried_out_89hc as hc
from src.teg_core_service.api import cross_teg_router as router
from src.teg_core_service.core.cross_teg import protocol as protocol_module
from src.teg_core_service.core.cross_teg.coordination_store import outcome_of
from src.teg_core_service.core.cross_teg.partner_rule import is_payer, same_ledger
from src.teg_core_service.database.models import (CrossTEGTransfer, CrossTEGTransferStatus as S, TEGTransaction, TransactionStatus,
                                                TransactionType)

PAYER, PAYEE, PAYING, PAID, FEE = hc.PAYER, hc.PAYEE, hc.PAYING, hc.PAID, hc.FEE
NET = Decimal("10") - FEE


PAYER_ID = "spiffe://a.example/service/teg-layer"          # the paying ledger's certificate
OTHER_ID = "spiffe://c.example/service/teg-layer"          # another frame's
AS_PARTNER = [{"teg_id": PAYING, "registry_id": "registry-a", "url": "https://a.example:8443"}]
OTHER_PARTNER = [{"teg_id": "teg-third", "registry_id": "registry-c", "url": "https://c.example:8443"}]
JOURNAL = Path(__file__).resolve().parents[1] / "src" / "teg_core_service" / "migrations" / "balance_journal.sql"


class Line(hc.Line):
    """The 89-HC line, with the question whether the paid side will ever credit, asked of that side's own route. `word` None
    is the route's answer; "silent" and "old" answer nothing; "other", "nameless" and "stranger" change what came back."""

    word = None

    def __init__(self):
        super().__init__()
        self.caller, self.partners, self.meet_at_the_word = PAYER_ID, list(AS_PARTNER), None

    async def prepare_transfer(self, transfer_id, request_data, auth_token):
        await self.paid.handle_incoming_message("prepare_request", {
            "transfer_id": transfer_id, "data": request_data, "auth_token": auth_token, "caller": self.caller})
        return {"status": "prepared", "transfer_id": transfer_id}

    async def asked_of_the_route(self, transfer_id):
        was = (router.transaction_coordinator, router._validate_cross_teg_auth, router._current_partners,
               router._own_trust_domain, router._own_operator_key)

        async def partners():
            return self.partners

        router.transaction_coordinator = self.paid
        router._validate_cross_teg_auth = lambda request, authorization="": self.caller
        router._current_partners = partners
        router._own_trust_domain, router._own_operator_key = (lambda: "b.example"), (lambda: "paid")
        try:
            return await router.refuse_for_good(None, transfer_id, None)
        finally:
            (router.transaction_coordinator, router._validate_cross_teg_auth, router._current_partners,
             router._own_trust_domain, router._own_operator_key) = was

    async def refuse_transfer(self, transfer_id, auth_token):
        if self.word == "silent":
            raise ConnectionError("no answer")
        if self.word == "old":
            raise RuntimeError("404 Not Found: this ledger has no such route")
        if self.meet_at_the_word is not None:
            await self.meet_at_the_word()
        said = await self.asked_of_the_route(transfer_id)   # a refusal of the route is raised, as the client raises it
        if self.word == "other":
            said = {**said, "transfer_id": "another"}
        if self.word == "nameless":
            said = {k: v for k, v in said.items() if k != "teg_id"}
        if self.word == "stranger":
            said = {**said, "teg_id": "teg-third"}
        return said


def stand():
    hc.A.fresh(**{PAYER: "100"})
    with hc.A.engine.begin() as c:     # the journal the ledger's own trigger writes, which the supply check reads
        c.execute(text("DROP TABLE IF EXISTS balance_ledger_journal"))
        c.connection.cursor().execute(JOURNAL.read_text())
    hc.B.fresh(**{PAYEE: "0", hc.FEES: "0"})
    line = Line()
    return line, hc.A.worker(line)


def asked(line, tid, **kw):
    """The route's own answer, or the status it refuses with."""
    for name, value in kw.items():
        setattr(line, name, value)
    try:
        return asyncio.run(line.asked_of_the_route(tid))["answer"]
    except router.HTTPException as e:
        return e.status_code


def rows_of_b(tid):
    with hc.B.sessions() as s:
        r = s.get(CrossTEGTransfer, tid)
        return None if r is None else (str(getattr(r.status, "value", r.status)).lower(), r.phase, r.source_identity)


def journal_of_the_move(tid):
    with hc.A.engine.connect() as c:
        return [(r.entry_type, r.delta_liquid, r.delta_locked) for r in c.execute(text(
            "SELECT entry_type, delta_liquid, delta_locked FROM balance_ledger_journal WHERE entry_ref = :t ORDER BY id"),
            {"t": tid})]


def stuck(tid, lose="request"):
    """A transfer decided and debited here whose commit has had no answer: the state the act is for."""
    line, paying = stand()
    line.lose = lose
    res = hc.send(paying, tid)
    assert res.error_code == "PARTIAL_COMMIT", (res.error_code, res.message)
    line.lose = None
    return line, paying


def give_back(paying, tid):
    return asyncio.run(paying.return_refused(tid, "the other network removed us"))


def commit_there(line, tid):
    """The commit reaches the paid ledger (late, or asked again): the error it raises, or None."""
    try:
        asyncio.run(line.paid.handle_incoming_message("commit_request", {"transfer_id": tid, "auth_token": "t"}))
    except Exception as e:  # noqa: BLE001
        return e
    return None


def prepare_there(line, tid):
    try:
        asyncio.run(line.prepare_transfer(tid, {
            "source_teg_id": PAYING, "source_registry_id": "registry-a", "source_agent_id": PAYER, "target_agent_id": PAYEE,
            "amount": "10", "currency": "TEG", "correlation_id": tid, "memo": None,
            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=120)).isoformat()}, "t"))
    except Exception as e:  # noqa: BLE001
        return e
    return None


def outcome(tid):
    with hc.A.sessions() as s:
        return outcome_of(s.get(CrossTEGTransfer, tid), from_before=False)


def test_on_never_the_units_go_back_once_and_the_record_is_asked_no_more():
    line, paying = stuck("hs-back")
    assert hc.A.balance(PAYER) == (Decimal("90"), Decimal("0"))
    assert give_back(paying, "hs-back") == "returned"
    assert hc.A.balance(PAYER) == (Decimal("100"), Decimal("0")), hc.A.balance(PAYER)
    assert hc.B.balance(PAYEE)[0] == 0
    assert hc.A.record("hs-back") == ("compensated", "returned")
    assert outcome("hs-back") == "nothing", "the registry reads that nothing moved and gives back what it counted"
    with hc.A.engine.connect() as c:
        rows = sorted((r.sender_agent_id, r.receiver_agent_id, r.amount) for r in c.execute(text(
            "SELECT sender_agent_id, receiver_agent_id, amount FROM teg_transactions WHERE amount <> 0")))
    assert rows == sorted([(PAYER, PAYEE, Decimal("10")), ("teg:system:cross_frame_escrow", PAYER, Decimal("10"))]), rows
    assert paying.store.open_commits() == (0, None)
    moves = journal_of_the_move("hs-back")
    assert [m[0] for m in moves] == ["cross_teg_escrow_lock", "cross_teg_escrow_release", "cross_teg_refund"], moves
    assert sum(m[1] for m in moves) == 0 and sum(m[2] for m in moves) == 0, moves   # nothing of it is left under way
    commits = len(line.asked)
    assert hc.repeat(paying) == [] and len(line.asked) == commits, "a returned transfer is asked again"


def test_pressed_again_the_same_answer_and_at_once_one_end():
    line, paying = stuck("hs-twice")
    both = []

    async def meet():   # both presses have found the record open before either writes
        both.append(1)
        for _ in range(200):
            if len(both) == 2:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("the two presses did not meet")

    line.meet_at_the_word = meet

    async def press_twice():
        return await asyncio.gather(paying.return_refused("hs-twice", "the other network removed us"),
                                    paying.return_refused("hs-twice", "the other network removed us"))

    assert asyncio.run(press_twice()) == ["returned", "returned"]
    line.meet_at_the_word = None
    assert give_back(paying, "hs-twice") == "returned"
    assert hc.A.balance(PAYER) == (Decimal("100"), Decimal("0")), f"returned more than once: {hc.A.balance(PAYER)}"
    assert [m[0] for m in journal_of_the_move("hs-twice")].count("cross_teg_refund") == 1


def test_after_never_no_commit_and_no_prepare_books_anything():
    line, paying = stuck("hs-late")
    assert give_back(paying, "hs-late") == "returned"
    assert commit_there(line, "hs-late") is not None, "a late commit was taken"
    assert prepare_there(line, "hs-late") is not None, "a late prepare was taken"
    assert commit_there(line, "hs-late") is not None
    assert hc.B.balance(PAYEE)[0] == 0 and hc.B.bookings("hs-late") == []
    assert hc.B.record("hs-late") == ("failed", "refused"), hc.B.record("hs-late")


def test_a_credit_the_paid_ledger_made_finishes_the_record_and_nothing_goes_back():
    line, paying = stuck("hs-there", lose="answer")
    assert give_back(paying, "hs-there") == "arrived"
    hc.whole("hs-there")


def test_without_its_word_nothing_changes():
    line, paying = stuck("hs-quiet")
    for word in ("silent", "old", "other", "nameless", "stranger"):
        line.word = word
        assert give_back(paying, "hs-quiet") == "no_word", word
        hc.open_after("hs-quiet", credited=False)
        with hc.B.engine.begin() as c:   # "other", "nameless", "stranger" reached the route: the paid record as it was
            c.execute(text("UPDATE cross_teg_transfers SET status = 'PREPARED', phase = 'prepare', completed_at = NULL, "
                           "error_message = NULL WHERE transfer_id = 'hs-quiet'"))
    line.word = None
    assert hc.repeat(paying) == ["hs-quiet"], "and it is still asked, and arrives when the other side answers again"
    hc.whole("hs-quiet")


def test_a_paid_ledger_that_lost_the_record_says_never_and_keeps_it():
    line, paying = stuck("hs-lost")
    hc.B.fresh(**{PAYEE: "0", hc.FEES: "0"})   # rebuilt: it holds no record of the transfer
    line.paid = hc.B.worker(None)
    assert give_back(paying, "hs-lost") == "returned"
    assert hc.A.balance(PAYER) == (Decimal("100"), Decimal("0"))
    assert rows_of_b("hs-lost") == ("failed", "refused", PAYER_ID)
    assert prepare_there(line, "hs-lost") is not None and commit_there(line, "hs-lost") is not None
    assert hc.B.balance(PAYEE)[0] == 0
    assert asked(line, "hs-lost") == "never", "the same asker is answered the same"
    assert asked(line, "hs-lost", caller=OTHER_ID) == 403


def test_one_that_is_no_partner_gets_the_answer_and_no_row():
    line, _ = stand()
    assert asked(line, "hs-nobody", partners=[]) == "never"
    assert rows_of_b("hs-nobody") is None, "somebody outside filled the table"
    assert asked(line, "hs-nobody", caller=OTHER_ID, partners=list(OTHER_PARTNER)) == "never"
    assert rows_of_b("hs-nobody") == ("failed", "refused", OTHER_ID)
    assert asked(line, "hs-shared", caller="shared-key") == 403
    assert rows_of_b("hs-shared") is None


def test_only_the_ledger_that_prepared_it_may_end_it_partner_or_not():
    line, _ = stand()
    assert prepare_there(line, "hs-who") is None
    assert rows_of_b("hs-who") == ("prepared", "prepare", PAYER_ID)
    for caller, partners in ((OTHER_ID, list(OTHER_PARTNER)), (OTHER_ID, AS_PARTNER + OTHER_PARTNER),
                             ("spiffe://a.example/operator/paid/svid-writer", list(AS_PARTNER)), ("shared-key", list(AS_PARTNER))):
        assert asked(line, "hs-who", caller=caller, partners=partners) == 403, caller
    # another peer prepares it again: who prepared it first stays
    line.caller = OTHER_ID
    assert prepare_there(line, "hs-who") is None
    assert rows_of_b("hs-who") == ("prepared", "prepare", PAYER_ID)
    assert asked(line, "hs-who", caller=OTHER_ID, partners=list(OTHER_PARTNER)) == 403
    # no partner any more, and another certificate path of the same frame: it is the same ledger
    assert asked(line, "hs-who", caller="spiffe://a.example/service/a-registry", partners=[]) == "never"
    assert rows_of_b("hs-who")[:2] == ("failed", "refused")


def test_who_prepared_is_the_verified_caller_never_what_the_body_says():
    line, _ = stand()
    body = {"source_teg_id": PAYING, "source_registry_id": "registry-a", "source_agent_id": PAYER, "target_agent_id": PAYEE,
            "amount": "10", "currency": "TEG", "correlation_id": "c", "memo": None, "source_identity": OTHER_ID,
            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=120)).isoformat()}
    asyncio.run(line.prepare_transfer("hs-claim", dict(body), "t"))
    assert rows_of_b("hs-claim") == ("prepared", "prepare", PAYER_ID)
    line.caller = None
    asyncio.run(line.prepare_transfer("hs-claim-2", dict(body), "t"))
    assert rows_of_b("hs-claim-2") == ("prepared", "prepare", None)


def test_the_migration_adds_the_column_and_a_second_boot_changes_nothing():
    spec = importlib.util.spec_from_file_location(
        "m0015", Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0015_cross_teg_source_identity.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert (migration.revision, migration.down_revision) == ("0015_cross_teg_source_identity", "0014_fx_reservations")
    hc.B.fresh()
    column = text("SELECT count(*) FROM information_schema.columns WHERE table_name = 'cross_teg_transfers' "
                  "AND column_name = 'source_identity'")
    with hc.B.engine.begin() as c:
        c.execute(text("ALTER TABLE cross_teg_transfers DROP COLUMN source_identity"))   # as an older release left it
        assert c.execute(column).scalar() == 0
        with Operations.context(MigrationContext.configure(c)):
            migration.upgrade()
            migration.upgrade()
        assert c.execute(column).scalar() == 1


def test_a_record_of_an_older_release_by_the_partner_entry_or_the_operators_name():
    line, _ = stand()
    line.caller = None                                   # made without an identity, as before this release
    assert prepare_there(line, "hs-before") is None
    assert rows_of_b("hs-before") == ("prepared", "prepare", None)
    assert asked(line, "hs-before", caller=PAYER_ID, partners=[]) == 403, "a removed frame cannot be matched: no word"
    assert asked(line, "hs-before", caller=OTHER_ID, partners=AS_PARTNER + OTHER_PARTNER) == 403
    assert asked(line, "hs-before", caller="spiffe://a.example/operator/somebody/svid-writer", partners=[]) == 403
    assert asked(line, "hs-before", caller=PAYER_ID, partners=list(AS_PARTNER)) == "never"
    who = dict(payer_teg_id="teg-layer-amsterdam", partners=[], own_trust_domain="eu.example", own_operator=None,
               prepared_by=None)
    assert is_payer("spiffe://eu.example/operator/amsterdam/svid-writer", **who)
    assert not is_payer("spiffe://eu.example/operator/lisbon/svid-writer", **who)
    assert is_payer("spiffe://eu.example/service/teg-layer", **who), "this TEG's own frame, as every leg treats it"
    assert not is_payer("shared-key", **who)
    assert not same_ledger("spiffe://eu.example/operator/amsterdam/x", "spiffe://eu.example/operator/lisbon/x")
    assert not same_ledger("spiffe://eu.example/service/teg-layer", "spiffe://asia.example/service/teg-layer")


def test_credited_is_read_from_the_books_and_the_record_and_said_to_be_unknown_where_they_differ():
    line, _ = stand()
    assert prepare_there(line, "hs-old-id") is None and commit_there(line, "hs-old-id") is None
    with hc.B.engine.begin() as c:   # an older release's form: the credit under another id, named by the record
        c.execute(text("UPDATE teg_transactions SET transaction_id = 'rx-old' WHERE transaction_id = 'hs-old-id'"))
        c.execute(text("UPDATE cross_teg_transfers SET credit_transaction_id = 'rx-old' WHERE transfer_id = 'hs-old-id'"))
    assert asked(line, "hs-old-id") == "credited"
    with hc.B.engine.begin() as c:   # a record that says it credited, and no such booking: nobody can tell
        c.execute(text("DELETE FROM teg_transactions WHERE transaction_id = 'rx-old'"))
    assert asked(line, "hs-old-id") == "not_known"
    assert rows_of_b("hs-old-id")[0] == "completed", "a record it cannot read is not ended"
    assert prepare_there(line, "hs-odd") is None
    with hc.B.sessions() as s:       # a booking under the transfer's id that is no credit
        s.add(TEGTransaction(transaction_id="hs-odd", sender_agent_id=PAYEE, receiver_agent_id=PAYEE, amount=Decimal("1"),
                             transaction_type=TransactionType.CROSS_TEG_SEND.value, status=TransactionStatus.COMPLETED))
        s.commit()
    assert asked(line, "hs-odd") == "not_known"


def test_what_is_not_open_is_not_returned():
    line, paying = stand()
    assert hc.send(paying, "hs-done").success
    assert give_back(paying, "hs-done") == "arrived", "a finished send says how it ended"
    assert give_back(paying, "hs-unknown") == "not_open"
    hc.whole("hs-done")
    assert asked(line, "hs-done") == "credited"
    try:
        paying.store.refuse_for_good("hs-done", PAYER_ID)
        raise AssertionError("a ledger refused a transfer it leads itself")
    except ValueError:
        pass
    hc.whole("hs-done")


def test_the_word_and_the_credit_take_turns():
    line, paying = stuck("hs-race")
    inside, go = threading.Event(), threading.Event()
    real = protocol_module.AgentCRUD.get_or_create

    def held(session, agent_id, *a, **kw):   # inside the credit, after it has looked whether it was refused
        inside.set()
        assert go.wait(20), "never released"
        return real(session, agent_id, *a, **kw)

    said, failed = [], []
    protocol_module.AgentCRUD.get_or_create = held
    try:
        credit = threading.Thread(target=lambda: failed.append(commit_there(line, "hs-race")))
        credit.start()
        assert inside.wait(20), "the credit did not start"
        word = threading.Thread(target=lambda: said.append(line.paid.store.refuse_for_good("hs-race", PAYER_ID)))
        word.start()
        word.join(1.5)
        assert word.is_alive(), f"the word did not wait for the credit: {said}"
        go.set()
        credit.join(20)
        word.join(20)
    finally:
        go.set()
        protocol_module.AgentCRUD.get_or_create = real
    assert failed == [None] and said == ["credited"], (failed, said)
    assert hc.B.balance(PAYEE)[0] == NET
    assert give_back(paying, "hs-race") == "arrived"
    hc.whole("hs-race")


def test_the_word_and_the_prepare_take_turns():
    line, paying = stand()
    inside, go, prepare = threading.Event(), threading.Event(), []
    real = line.paid.store._get_session

    def held_session():
        session, gen = real()
        merge = session.merge

        def held(obj, *a, **kw):   # inside the prepare, after it has looked what the record says
            if threading.current_thread() in prepare:
                inside.set()
                assert go.wait(20), "never released"
            return merge(obj, *a, **kw)

        session.merge = held
        return session, gen

    said, failed = [], []
    line.paid.store._get_session = held_session
    try:
        prepare.append(threading.Thread(target=lambda: failed.append(prepare_there(line, "hs-prep"))))
        prepare[0].start()
        assert inside.wait(20), "the prepare did not start"
        word = threading.Thread(target=lambda: said.append(line.paid.store.refuse_for_good("hs-prep", PAYER_ID)))
        word.start()
        word.join(1.5)
        assert word.is_alive(), f"the word did not wait for the prepare: {said}"
        go.set()
        prepare[0].join(20)
        word.join(20)
    finally:
        go.set()
        line.paid.store._get_session = real
    assert failed == [None] and said == ["never"], (failed, said)
    assert rows_of_b("hs-prep")[:2] == ("failed", "refused"), rows_of_b("hs-prep")
    assert commit_there(line, "hs-prep") is not None and hc.B.balance(PAYEE)[0] == 0


def test_a_returned_transfer_is_never_sent_again_under_its_id():
    line, paying = stuck("hs-again")
    with hc.B.sessions() as s:   # the paid ledger lost its record, and counts this one as no partner now
        s.delete(s.get(CrossTEGTransfer, "hs-again"))
        s.commit()
    line.partners = []
    assert give_back(paying, "hs-again") == "returned"
    assert rows_of_b("hs-again") is None, "the word was given without a row: nothing over there stops a second run"
    line.partners = list(AS_PARTNER)     # a partner again
    before = (hc.A.balance(PAYER), hc.B.balance(PAYEE), len(line.asked))

    def said(res):
        assert (res.success, res.error_code) == (False, "GIVEN_BACK") and "new id" in res.message, (res.error_code, res.message)
        assert (hc.A.balance(PAYER), hc.B.balance(PAYEE), len(line.asked)) == before and rows_of_b("hs-again") is None
        assert hc.A.record("hs-again") == ("compensated", "returned")

    said(hc.send(paying, "hs-again"))
    real = paying.store.save_source_coordination

    def not_reached(**kw):
        raise AssertionError("a returned transfer got as far as its record being written")

    paying.store.save_source_coordination = not_reached   # the guard answers by itself
    try:
        said(hc.send(paying, "hs-again"))
    finally:
        paying.store.save_source_coordination = real
    # a request that passed the guard before the units went back meets the write
    assert real(transfer_id="hs-again", correlation_id="hs-again", source_agent_id=PAYER, target_agent_id=PAYEE, target_teg_id=PAID,
                target_registry_id="registry-b", source_registry_id="registry-a", amount=Decimal("10"), currency="TEG",
                expires_at=hc.request("hs-again").expires_at) == "returned"
    assert hc.A.record("hs-again") == ("compensated", "returned")


def test_the_async_lock_answers_a_returned_id_the_same_way():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from src.teg_core_service.database import db_session

    line, paying = stuck("hs-async")
    assert give_back(paying, "hs-async") == "returned"
    was = (router._require_local_caller, router._require_current_partner, db_session.AsyncSessionLocal)

    async def allowed(*a, **kw):
        return None

    async def lock():
        engine = create_async_engine(hc.A.engine.url.set(drivername="postgresql+asyncpg"))
        db_session.AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)
        try:
            return await router.lock_async({"transfer_id": "hs-async", "sender_did": PAYER, "amount": "10"}, None, None)
        finally:
            await engine.dispose()

    router._require_local_caller, router._require_current_partner = (lambda *a: PAYER_ID), allowed
    try:
        answer = asyncio.run(lock())
    except router.HTTPException as e:
        answer = e.status_code
    finally:
        router._require_local_caller, router._require_current_partner, db_session.AsyncSessionLocal = was
    assert answer == 409, f"'already locked' lets the registry have the paid side credit: {answer}"
    assert hc.A.balance(PAYER) == (Decimal("100"), Decimal("0"))


def test_a_record_decided_without_its_debit_only_releases_its_lock():
    line, paying = stand()
    assert prepare_there(line, "hs-old") is None
    with hc.A.engine.begin() as c:
        c.execute(text("UPDATE agent_teg_profiles SET locked_balance = 10 WHERE agent_id = :a"), {"a": PAYER})
    hc._record("hs-old", S.COMMITTED, datetime.now(timezone.utc) - timedelta(minutes=10), locked=True)
    assert give_back(paying, "hs-old") == "returned"
    assert hc.A.balance(PAYER) == (Decimal("100"), Decimal("0")), hc.A.balance(PAYER)
    assert hc.A.bookings("hs-old") == [] and hc.A.record("hs-old") == ("compensated", "returned")


def test_the_admin_route_answers_by_what_happened():
    line, paying = stuck("hs-route")
    was = router.transaction_coordinator

    def admin(tid, reason="the other network removed us"):
        router.transaction_coordinator = paying
        try:
            return 200, asyncio.run(router.return_refused_transfer(tid, {"reason": reason}, None))
        except router.HTTPException as e:
            return e.status_code, str(e.detail).split(":")[0]
        finally:
            router.transaction_coordinator = was

    assert admin("hs-route", reason="x")[0] == 400
    assert admin("hs-none") == (409, "not_open")
    line.word = "silent"
    assert admin("hs-route") == (503, "no_word")
    line.word = None
    assert admin("hs-route") == (200, {"transfer_id": "hs-route", "outcome": "returned"})
    assert asked(line, "hs-route") == "never"
    assert hc.A.balance(PAYER) == (Decimal("100"), Decimal("0"))
    line.paid = paying          # the paying ledger's own record is never refused from outside
    assert asked(line, "hs-route") == 409


def test_a_repeat_that_is_refused_is_logged_as_an_error_once():
    line, paying = stuck("hs-log")
    said = []

    class Keep(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.ERROR and "hs-log" in record.getMessage() + str(record.args or "") or \
                    record.levelno >= logging.ERROR and "Remote commit" in record.getMessage():
                said.append(record.getMessage())

    logger = logging.getLogger("src.teg_core_service.core.cross_teg.coordinator")
    keep = Keep()
    logger.addHandler(keep)
    paying._told_open.clear()   # as a new process: the first send's error is not counted against the repeats
    line.lose = "request"
    try:
        for _ in range(3):
            assert hc.repeat(paying) == []
    finally:
        logger.removeHandler(keep)
    assert len([m for m in said if "Remote commit" in m]) == 1, said


TESTS = [
    test_on_never_the_units_go_back_once_and_the_record_is_asked_no_more,
    test_pressed_again_the_same_answer_and_at_once_one_end,
    test_after_never_no_commit_and_no_prepare_books_anything,
    test_a_credit_the_paid_ledger_made_finishes_the_record_and_nothing_goes_back,
    test_without_its_word_nothing_changes,
    test_a_paid_ledger_that_lost_the_record_says_never_and_keeps_it,
    test_one_that_is_no_partner_gets_the_answer_and_no_row,
    test_only_the_ledger_that_prepared_it_may_end_it_partner_or_not,
    test_who_prepared_is_the_verified_caller_never_what_the_body_says,
    test_the_migration_adds_the_column_and_a_second_boot_changes_nothing,
    test_a_record_of_an_older_release_by_the_partner_entry_or_the_operators_name,
    test_credited_is_read_from_the_books_and_the_record_and_said_to_be_unknown_where_they_differ,
    test_what_is_not_open_is_not_returned,
    test_the_word_and_the_credit_take_turns,
    test_the_word_and_the_prepare_take_turns,
    test_a_returned_transfer_is_never_sent_again_under_its_id,
    test_the_async_lock_answers_a_returned_id_the_same_way,
    test_a_record_decided_without_its_debit_only_releases_its_lock,
    test_the_admin_route_answers_by_what_happened,
    test_a_repeat_that_is_refused_is_logged_as_an_error_once,
]


def _alarm(signum, frame):
    raise TimeoutError("a test did not come to an end in 60 s")


if __name__ == "__main__":
    hc._make_paid_database()
    hc.B = hc.Ledger(PAID, hc._URL.set(database=hc._PAID_DB))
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
