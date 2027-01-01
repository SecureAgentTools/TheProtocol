"""V0687 87-EV: why units were issued stays on the ledger's own row, and no event carries it.

The registry's audit log keeps the words of an act for a year; the ledger keeps the reason of an issue as long as the
transaction itself, in the form its other treasury moves have ("treasury:<reason>"). An event about these units names ids,
amounts and a fixed code.

On the real route (issue_tokens) and the service a TEG boots with (patch_transfer_service), with the journal's real trigger
and the outbox's real cycle, against a THROWAWAY database from DATABASE_URL, in a schema of its own (the world of
test_ledger_event_ties_cycle_v0677). Every event the TEG builds is kept before the emission policy is asked:

  1. an issue with a reason: its row says it. Neither the event of the issue, nor the one of the same issue asked again under
     its key, nor those of what the units do next (a transfer, the ledger's own record of each movement) does;
  2. a reason longer than the column is cut to it, and the units are issued;
  3. an issue without a reason leaves the column empty, as before.

Run:  python tests/test_issue_reason_v0687.py   (inside a container with the TEG deps, PYTHONPATH naming src)
"""
import asyncio
import json
import sys
import uuid
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_ledger_event_ties_cycle_v0677 as base  # noqa: E402  (its module sets the environment and the source path)
from sqlalchemy import text  # noqa: E402

TARGET = "did:theprotocol:issue-reason-target"
WORDS = "Zq7 words that a person typed"


async def _with_issues(body):
    """base._with_teg with the service a TEG boots with, and every event it builds kept in the order it was built."""
    from teg_core_service import transfer_service_enhanced as tse
    from teg_core_service.api.v1 import endpoints_admin_enhanced as admin
    from teg_core_service.database import crud, db_session
    from teg_core_service.event_emitter import EventEmitter
    original, emit, sessions, built = crud.TransferService, EventEmitter.emit, db_session.SessionLocal, []

    async def _keep(self, event_type, aggregate_id, data, aggregate_type="Agent", metadata=None, idempotency_key=None):
        built.append({"event_type": event_type, "aggregate_id": aggregate_id, "data": data, "metadata": metadata,
                      "idempotency_key": idempotency_key})
        return True

    async def inside(eng, Session, tr, ob, store):
        db_session.SessionLocal = Session       # an agent's first row is written over a session of its own: in this schema too

        async def issue(amount, reason=None, key=None):
            db = Session()
            try:
                return await admin.issue_tokens(
                    request=admin.AdminTokenIssuanceRequest(target_agent_id=TARGET, amount=Decimal(amount), reason=reason),
                    is_admin=True, idempotency_key=key, mint_proxy_secret=None, db=db)
            finally:
                db.close()

        async def events():
            """What the TEG built by now: its own emits (fire and forget) and the outbox's."""
            await asyncio.gather(*(t for t in asyncio.all_tasks() if t is not asyncio.current_task()))
            await ob._cycle_once()
            return built + store.emits

        def row(issued):
            with eng.connect() as c:
                return c.execute(text("SELECT transaction_type, amount, attached_message FROM teg_transactions "
                                      "WHERE transaction_id = :t"), {"t": issued.transaction_id}).one()
        await body(eng, Session, issue, events, row)
    tse.patch_transfer_service()
    EventEmitter.emit = _keep
    try:
        assert admin.TransferService is tse.EnhancedTransferService       # the route's real service, as at boot
        await base._with_teg(inside)
    finally:
        EventEmitter.emit, db_session.SessionLocal = emit, sessions
        for m in list(sys.modules.values()):
            if getattr(m, "TransferService", None) is tse.EnhancedTransferService:
                setattr(m, "TransferService", original)


def test_the_reason_of_an_issue_stays_on_its_row_and_no_event_carries_it():
    async def body(eng, Session, issue, events, row):
        key = str(uuid.uuid4())
        issued = await issue("7", WORDS, key)
        assert tuple(row(issued)) == ("issuance", Decimal("7"), f"treasury:{WORDS}"), row(issued)
        again = await issue("7", WORDS, key)
        assert again.transaction_id == issued.transaction_id and again.new_target_balance == Decimal("7"), again
        from teg_core_service.database import crud
        db = Session()
        try:
            moved = crud.TransferService.execute_transfer(db=db, sender_id=TARGET, receiver_id=base.RECEIVER,
                                                          amount=Decimal("2"), fee_amount=Decimal("0"))
            assert moved.status.value == "completed", moved.status
        finally:
            db.close()
        got = await events()
        assert [e["event_type"] for e in got] == ["TokensIssued", "TokensTransferred", "LedgerBalanceChanged", "LedgerBalanceChanged"], got
        assert got[0]["data"] == {"amount": "7", "transaction_id": issued.transaction_id, "issued_by": "admin",
                                  "reason": "admin_issuance"}, got[0]
        assert [e["data"]["kind"] for e in got[2:]] == ["mint", "transfer"], got
        assert WORDS not in json.dumps(got, default=str) and WORDS not in issued.model_dump_json(), got
        with eng.connect() as c:
            assert WORDS not in str(c.execute(text("SELECT * FROM balance_ledger_journal")).all()), "the journal names no reason"
    base._run(_with_issues(body))


def test_a_long_reason_is_cut_to_the_column_and_the_units_are_issued():
    async def body(eng, Session, issue, events, row):
        issued = await issue("3", "r" * 400)
        assert issued.status == "completed" and issued.new_target_balance == Decimal("3"), issued
        assert row(issued).attached_message == ("treasury:" + "r" * 400)[:256], row(issued)
    base._run(_with_issues(body))


def test_an_issue_without_a_reason_leaves_the_column_empty():
    async def body(eng, Session, issue, events, row):
        for reason in (None, ""):
            assert row(await issue("1", reason)).attached_message is None, reason
    base._run(_with_issues(body))


def test_a_mint_whose_teg_stopped_right_after_its_commit_is_answered_under_its_key():
    """92-UK2: the key's answer is written in the same commit as the units, so a repeat finds it, however soon the TEG stopped."""
    class Stopped(BaseException):
        pass

    async def body(eng, Session, issue, events, row):
        from teg_core_service.api.v1 import endpoints_admin_enhanced as admin
        key, real = str(uuid.uuid4()), admin.log_transaction

        def gone(*a, **k):
            raise Stopped()              # the first thing the route does after the units are committed
        admin.log_transaction = gone
        try:
            await issue("5", None, key)
            raise AssertionError("the TEG did not stop")
        except Stopped:
            pass
        finally:
            admin.log_transaction = real
        again = await issue("5", None, key)
        assert again.new_target_balance == Decimal("5") and again.status == "completed", again
        with eng.connect() as c:
            assert c.execute(text("SELECT count(*) FROM teg_transactions WHERE receiver_agent_id = :t"), {"t": TARGET}).scalar() == 1
    base._run(_with_issues(body))


TESTS = [
    test_the_reason_of_an_issue_stays_on_its_row_and_no_event_carries_it,
    test_a_long_reason_is_cut_to_the_column_and_the_units_are_issued,
    test_an_issue_without_a_reason_leaves_the_column_empty,
    test_a_mint_whose_teg_stopped_right_after_its_commit_is_answered_under_its_key,
]

if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
