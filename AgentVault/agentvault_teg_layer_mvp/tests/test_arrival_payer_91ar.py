"""V0691 91-AR: an arrival from another ledger names its payer in the list of an account's payments.

The ledger's own list routes (the wallet's and the JWT-SVID twin) on two real Postgres ledgers.

  named      the row of a payment from another ledger carries `arrival` with the payer, the paying ledger and the note its
             record holds; its sender stays the receiving account, as before
  quiet      a row without a record has no `arrival`; a record that does not know the payer says null, never "unknown"; a
             payment inside this ledger and a payment that came back have none
  one read   the records of a page are read in one statement, and a page without an arrival asks none
  pages      rows of one instant keep one order, newest number first, so pages by offset give each row once

Run: python tests/test_arrival_payer_91ar.py   (inside a container with the TEG deps and DATABASE_URL of a throwaway database)
"""
import asyncio
import os
import signal
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import event, text

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

import tests.test_decided_move_is_carried_out_89hc as hc
from src.teg_core_service.api.v1 import endpoints_token as route
from src.teg_core_service.api.v1 import endpoints_token_jwt_svid as twin
from src.teg_core_service.database.models import TEGTransaction, TransactionStatus

B_ = "did:theprotocol:b"
NOTE = "guildref:order-1:xf"


def arrived(tid=None, note=NOTE):
    """One payment of 10 from the paying ledger to the payee, made the ledgers' own way; returns its number."""
    tid = tid or str(uuid.uuid4())
    line = hc.Line()
    asked = hc.request(tid)
    asked.memo = note
    asyncio.run(hc.A.worker(line).coordinate_transfer(asked))
    return tid


def listed(agent, routes=route, limit=100, offset=0):
    session = hc.B.sessions()
    try:
        more = {"transaction_type": None, "start_date": None, "end_date": None} if routes is route else {}
        return asyncio.run(routes.get_transaction_history(agent_id=agent, limit=limit, offset=offset, db=session, **more))
    finally:
        session.close()


def stand():
    hc.A.fresh(**{hc.PAYER: "100"})
    hc.B.fresh(**{hc.PAYEE: "0", hc.FEES: "0", B_: "50"})


def add(tid, sender, receiver, kind="cross_teg_receive", at=None):
    with hc.B.sessions() as s:
        s.add(TEGTransaction(transaction_id=tid, sender_agent_id=sender, receiver_agent_id=receiver, amount=Decimal("1"),
                             fee_amount=Decimal("0"), transaction_type=kind, status=TransactionStatus.COMPLETED,
                             **({"timestamp": at} if at else {})))
        s.commit()


def test_an_arrival_names_its_payer_on_both_lists():
    stand()
    tid = arrived()
    for routes in (route, twin):
        [row] = [r for r in listed(hc.PAYEE, routes).transactions if r.transaction_id == tid]
        assert row.transaction_type == "cross_teg_receive" and row.sender_agent_id == hc.PAYEE, row
        assert row.arrival is not None, row
        assert (row.arrival.payer, row.arrival.source_teg_id, row.arrival.note) == (hc.PAYER, hc.PAYING, NOTE), row.arrival


def test_what_the_ledger_does_not_know_it_does_not_say():
    stand()
    unnamed = arrived()
    with hc.B.engine.begin() as c:
        c.execute(text("UPDATE cross_teg_transfers SET source_agent_id = 'unknown' WHERE transfer_id = :t"), {"t": unnamed})
    no_record, back, inside = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    add(no_record, hc.PAYEE, hc.PAYEE)
    add(back, "teg:system:cross_frame_escrow", hc.PAYEE)
    add(inside, B_, hc.PAYEE, kind="transfer")
    by_id = {r.transaction_id: r for r in listed(hc.PAYEE).transactions}
    assert by_id[unnamed].arrival is not None and by_id[unnamed].arrival.payer is None, by_id[unnamed]
    assert by_id[unnamed].arrival.note == NOTE
    assert [by_id[t].arrival for t in (no_record, back, inside)] == [None, None, None]


def test_the_records_of_a_page_are_read_in_one_statement():
    stand()
    for _ in range(3):
        arrived()
    asked = []

    def seen(conn, cursor, statement, *_):
        if "cross_teg_transfers" in statement:
            asked.append(statement)
    event.listen(hc.B.engine, "before_cursor_execute", seen)
    try:
        rows = listed(hc.PAYEE).transactions
        add(str(uuid.uuid4()), B_, "did:theprotocol:c", kind="transfer")
        plain = listed("did:theprotocol:c").transactions
    finally:
        event.remove(hc.B.engine, "before_cursor_execute", seen)
    assert len([r for r in rows if r.arrival is not None]) == 3 and len(plain) == 1, (rows, plain)
    assert len(asked) == 1, ("one statement for the page with arrivals, none for the page without", asked)


def test_rows_of_one_instant_keep_one_order_across_pages():
    stand()
    at = datetime.now(timezone.utc) - timedelta(hours=1)
    ids = [str(uuid.uuid4()) for _ in range(9)]
    for i, tid in enumerate(ids):
        add(tid, B_, hc.PAYEE, kind="transfer", at=at) if i % 2 else add(tid, hc.PAYEE, B_, kind="transfer", at=at)
    pages = [r.transaction_id for offset in range(0, 9, 2) for r in listed(hc.PAYEE, limit=2, offset=offset).transactions]
    assert pages == sorted(ids, reverse=True), pages
    assert [r.transaction_id for r in listed(hc.PAYEE, twin).transactions] == sorted(ids, reverse=True)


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
