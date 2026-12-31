"""V0691 91-JR: a payment's own row says when, and in which booking, it was booked.

The ledger's own movers on a real Postgres, with the balance journal's trigger and migration 0016.

  single     one payment: its first commit writes the row pending with neither value, its second one moves and completes it,
             and the row's pair is the pair of the three balance rows (payer, payee, fee)
  bulk       three payments in one call, two of them from one account: all three rows carry one pair, each account has one
             balance row with it, and that row's change is the sum of its payments
  between    a payment to another ledger and its arrival there, the same on both sides; a refused one and one written down as
             failed carry neither value
  others     units issued, a treasury move and an exchange's leg: row and balance rows agree
  own words  values a writer puts into the two columns itself are overwritten; a completed row keeps its pair when other
             fields change
  migration  on a table without the columns, and twice in a row; a writer that does not know the columns still gets them filled

Run: python tests/test_booked_when_91jr.py   (inside a container with the TEG deps and DATABASE_URL of a throwaway database)
"""
import asyncio
import importlib.util
import os
import signal
import sys
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from alembic.migration import MigrationContext
from alembic.operations import Operations

import tests.test_decided_move_is_carried_out_89hc as hc
from src.teg_core_service.api.v1 import endpoints_exchange_admin as exchange
from src.teg_core_service.api.v1 import endpoints_token as route
from src.teg_core_service.api.v1.schemas import BulkTransferItem, BulkTransferRequest
from src.teg_core_service.database import crud
from src.teg_core_service.database.models import TransactionStatus

A_, B_, C_ = "did:theprotocol:a", "did:theprotocol:b", "did:theprotocol:c"
_ROOT = Path(__file__).resolve().parents[1]
JOURNAL_SQL = (_ROOT / "src" / "teg_core_service" / "migrations" / "balance_journal.sql").read_text()
_spec = importlib.util.spec_from_file_location("booked_when_0016", _ROOT / "alembic" / "versions" / "0016_booked_when.py")
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)


def migrate(ledger):
    with ledger.engine.connect() as conn:
        context = MigrationContext.configure(conn)
        with context.begin_transaction():
            with Operations.context(context):
                migration.upgrade()


def tables(ledger, *, booked=True, **balances):
    """The ledger's tables as it boots, the balance journal, and (unless told otherwise) migration 0016."""
    with ledger.engine.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS balance_ledger_journal CASCADE"))
    ledger.fresh(**balances)
    with ledger.engine.begin() as c:
        c.exec_driver_sql(JOURNAL_SQL)
    if booked:
        migrate(ledger)


def stand():
    tables(hc.A, **{A_: "100", B_: "50"})


def rows(ledger, **where):
    named = " AND ".join(f"{k} = :{k}" for k in where) or "true"
    with ledger.engine.connect() as c:
        return c.execute(text("SELECT transaction_id, sender_agent_id, receiver_agent_id, amount, status::text AS status, "
                              f"transaction_type, booked_at, booked_txid FROM teg_transactions WHERE {named}"), where).all()


def balance_rows(ledger, txid):
    """The balance rows of one booking: account -> (change, at)."""
    with ledger.engine.connect() as c:
        found = c.execute(text("SELECT agent_id, delta_liquid, delta_locked, changed_at FROM balance_ledger_journal "
                               "WHERE txid = :t AND (delta_liquid <> 0 OR delta_locked <> 0)"), {"t": txid}).all()
    assert len({r.agent_id for r in found}) == len(found), f"an account has two balance rows of one booking: {found}"
    return {r.agent_id: (r.delta_liquid, r.changed_at) for r in found}


def booked_with(ledger, row):
    """The balance rows that carry the row's own pair; each with the row's own instant."""
    assert row.booked_at is not None and row.booked_txid is not None, f"not booked: {row}"
    found = balance_rows(ledger, row.booked_txid)
    assert found and all(at == row.booked_at for _, at in found.values()), f"{row.booked_at} is not the balance rows' instant: {found}"
    return {agent: change for agent, (change, _) in found.items()}


def empty(row):
    return row.booked_at is None and row.booked_txid is None


def pay(sender, receiver, amount, fee="0", **more):
    with hc.A.sessions() as s:
        return crud.TransferService.execute_transfer(db=s, sender_id=sender, receiver_id=receiver, amount=Decimal(amount),
                                                     fee_amount=Decimal(fee), **more).transaction_id


def test_a_single_payment_is_booked_with_its_three_balance_rows():
    stand()
    first, real = {}, crud.TransactionCRUD.create_transfer

    def after_the_first_commit(db, *a, **k):
        written = real(db, *a, **k)
        first["row"] = rows(hc.A, transaction_id=written.transaction_id)[0]
        return written

    crud.TransactionCRUD.create_transfer = staticmethod(after_the_first_commit)
    try:
        tid = pay(A_, B_, "10", "0.05")
    finally:
        crud.TransactionCRUD.create_transfer = staticmethod(real)
    assert first["row"].status == "pending" and empty(first["row"]), first
    row = rows(hc.A, transaction_id=tid)[0]
    assert row.status == "completed"
    assert booked_with(hc.A, row) == {A_: Decimal("-10.05"), B_: Decimal("10"), hc.FEES: Decimal("0.05")}


def test_three_payments_of_one_call_share_one_booking():
    stand()
    items = [BulkTransferItem(sender_agent_id=s, receiver_agent_id=r, amount=a, fee_amount=f)
             for s, r, a, f in ((A_, B_, "10", "0.05"), (A_, C_, "5", "0.025"), (B_, C_, "1", "0"))]
    session = hc.A.sessions()
    try:
        out = asyncio.run(route.bulk_transfer_tokens(BulkTransferRequest(transfers=items), True, session)).results
    finally:
        session.close()
    assert [r.status for r in out] == ["completed"] * 3, out
    written = rows(hc.A)
    assert len(written) == 3 and len({(r.booked_at, r.booked_txid) for r in written}) == 1, written
    assert booked_with(hc.A, written[0]) == {A_: Decimal("-15.075"), B_: Decimal("9"), C_: Decimal("6"), hc.FEES: Decimal("0.075")}


def test_a_payment_to_another_ledger_and_its_arrival_and_a_refused_one():
    tables(hc.A, **{hc.PAYER: "100"})
    tables(hc.B, **{hc.PAYEE: "0", hc.FEES: "0"})
    worker = hc.A.worker(hc.Line())
    tid = str(uuid.uuid4())
    hc.send(worker, tid)
    sent = [r for r in rows(hc.A, transaction_id=tid)]
    assert [r.status for r in sent] == ["completed"], sent
    assert booked_with(hc.A, sent[0])[hc.PAYER] == Decimal("-10")
    arrived = rows(hc.B, receiver_agent_id=hc.PAYEE)
    assert [r.transaction_type for r in arrived] == ["cross_teg_receive"], arrived
    there = booked_with(hc.B, arrived[0])
    assert there == {hc.PAYEE: Decimal("10") - hc.FEE, hc.FEES: hc.FEE}, there
    before = {r.transaction_id for r in rows(hc.A)}
    try:
        hc.send(worker, str(uuid.uuid4()), "1000")
    except Exception:  # noqa: BLE001  a refusal is what is asked for
        pass
    refused = [r for r in rows(hc.A) if r.transaction_id not in before and r.status != "completed"]
    assert all(empty(r) for r in refused), refused
    try:
        pay(hc.PAYER, B_, "1000")
    except Exception:  # noqa: BLE001
        pass
    failed = rows(hc.A, status="failed")
    assert failed and all(empty(r) for r in failed), failed


def test_issued_units_a_treasury_move_and_an_exchange_leg():
    escrow = exchange.EXCHANGE_ESCROW_DID
    tables(hc.A, **{A_: "100", escrow: "20"})
    with hc.A.sessions() as s:
        issued = crud.TransferService.execute_issuance(s, B_, Decimal("7")).transaction_id
    assert booked_with(hc.A, rows(hc.A, transaction_id=issued)[0]) == {B_: Decimal("7")}
    grant = pay(A_, C_, "3", entry_type="treasury_grant")
    assert booked_with(hc.A, rows(hc.A, transaction_id=grant)[0]) == {A_: Decimal("-3"), C_: Decimal("3")}
    session = hc.A.sessions()
    try:
        leg = asyncio.run(exchange.exchange_move(exchange.ExchangeMoveRequest(
            from_did="@exchange_escrow", to_did=B_, amount=Decimal("4"), idempotency_key=str(uuid.uuid4())), True, session))
    finally:
        session.close()
    assert booked_with(hc.A, rows(hc.A, transaction_id=leg.transaction_id)[0]) == {escrow: Decimal("-4"), B_: Decimal("4")}


def test_values_a_writer_brings_are_overwritten_and_a_booked_pair_stays():
    stand()
    own = "INSERT INTO teg_transactions (transaction_id, receiver_agent_id, amount, status, transaction_type, booked_at, booked_txid) " \
          "VALUES (:t, :r, 1, :s, 'transfer', '2000-01-01', 1)"
    done, waiting = str(uuid.uuid4()), str(uuid.uuid4())
    with hc.A.engine.begin() as c:
        c.execute(text(own), {"t": done, "r": B_, "s": "completed"})
        c.execute(text(own), {"t": waiting, "r": B_, "s": "pending"})
        now = c.execute(text("SELECT now(), txid_current()")).one()
    row = rows(hc.A, transaction_id=done)[0]
    assert (row.booked_at, row.booked_txid) == (now[0], now[1]), (row, now)
    assert empty(rows(hc.A, transaction_id=waiting)[0])
    with hc.A.engine.begin() as c:
        c.execute(text("UPDATE teg_transactions SET reputation_signal_applied = true, booked_at = '2000-01-01', booked_txid = 1 "
                       "WHERE transaction_id = :t"), {"t": done})
        c.execute(text("UPDATE teg_transactions SET booked_at = '2000-01-01', booked_txid = 1 WHERE transaction_id = :t"), {"t": waiting})
    assert rows(hc.A, transaction_id=done)[0] == row
    assert empty(rows(hc.A, transaction_id=waiting)[0])
    with hc.A.sessions() as s:
        crud.TransactionCRUD.update_status(s, waiting, TransactionStatus.FAILED, "refused")
    assert empty(rows(hc.A, transaction_id=waiting)[0])


def test_the_migration_on_a_table_without_the_columns_twice_and_a_writer_that_does_not_know_them():
    tables(hc.A, booked=False, **{A_: "100"})
    with hc.A.engine.begin() as c:
        c.execute(text("ALTER TABLE teg_transactions DROP COLUMN booked_at, DROP COLUMN booked_txid"))
    migrate(hc.A)
    migrate(hc.A)
    with hc.A.engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname = :n AND tgrelid = to_regclass('teg_transactions')"),
                         {"n": migration.TRIGGER}).scalar() == 1
        assert c.execute(text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:n)"),
                         {"n": migration.INDEX}).scalar() is True
    old = str(uuid.uuid4())
    with hc.A.engine.begin() as c:      # what a ledger without the columns writes: the row pending, then completed with the move
        c.execute(text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, status, "
                       "transaction_type) VALUES (:t, :s, :r, 1, 'pending', 'transfer')"), {"t": old, "s": A_, "r": B_})
    with hc.A.engine.begin() as c:
        c.execute(text("UPDATE agent_teg_profiles SET token_balance = token_balance - 1 WHERE agent_id = :a"), {"a": A_})
        c.execute(text("UPDATE teg_transactions SET status = 'completed' WHERE transaction_id = :t"), {"t": old})
    assert booked_with(hc.A, rows(hc.A, transaction_id=old)[0]) == {A_: Decimal("-1")}


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]


def _alarm(*_):
    raise TimeoutError("a scenario ran over its time")


if __name__ == "__main__":
    hc._make_paid_database()
    hc.B = hc.Ledger(hc.PAID, hc._URL.set(database=hc._PAID_DB))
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
