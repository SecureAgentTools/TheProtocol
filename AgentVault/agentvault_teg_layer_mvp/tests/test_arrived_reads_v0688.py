"""V0688 88-LN: what arrived here, as this TEG's own rows hold it (api/v1/endpoints_forensics.py: POST /forensics/arrived), and the
receiving row keeping the memo and the account the units came from.

The registry pays out of an FX route, opens a buy on the exchange and emits the event of a balance sync only from what its own ledger
holds of the transfer, not from what a peer's request says. This is the ledger's side: a receiving row (role "target") of a completed
transfer, by transfer id or by receiver in a window.
  found      only the completed receiving rows: not the sending side's record, not a prepared or failed one, not another receiver
  fields     the sender, the receiver, the gross amount, the credit and the fee that the credit leg booked, the memo
  window     by receiver in a window, narrowed by sender and by memo; through an index on the receiver (idx_cross_teg_target or the single one)
  cap        at most 100 rows, the cap named
  bounds     a request names transfer ids or a receiver; a receiver names a window of at most 31 days
  read only  the read runs in the request's READ ONLY transaction
  kept       the two-phase receiving row keeps the memo from the prepare, and the account the units came from through the commit (the
             commit's merge reset it to "unknown"); the asynchronous credits keep the memo they were given

Integration test (real Postgres, the route function called with a real session) against a THROWAWAY database (DATABASE_URL), never a
production schema. Runner style (python tests/test_arrived_reads_v0688.py) for the CI job's "<passed>/<total> passed".
"""
import asyncio
import os
import signal
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine, select, text                                # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402

from src.teg_core_service.core.cross_teg.coordination_store import CoordinationStore  # noqa: E402
from src.teg_core_service.core.cross_teg.messages import TransferAcceptRequest    # noqa: E402
from src.teg_core_service.core.cross_teg.protocol import CrossTEGTransferProtocol  # noqa: E402
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
from src.teg_core_service.database.models import (                                # noqa: E402
    Base, CrossTEGTransfer, CrossTEGTransferStatus, TEGTransaction)
import src.teg_core_service.api.v1.endpoints_forensics as fr                      # noqa: E402

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)

R = "did:theprotocol:1cba7a97-router"                       # the local frame's @fx_router
S = "did:theprotocol:other.frame:sender"                    # the account the units came from, on another frame
X = "did:theprotocol:other.frame:someone-else"
OTHER = "did:theprotocol:1cba7a97-someone"
RID = "ff8f6708-f307-4889-8e67-f106e488b4c0"
M = f"fxroute:{RID}:ingress"
T0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
ARRIVED = "7b1c0f70-0b5e-4d5b-9f17-0a2d9d3b6f01"


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _row(tid, sender, receiver, memo, minute, role="target", status=CrossTEGTransferStatus.COMPLETED, credit_tx=None, amount="100"):
    return CrossTEGTransfer(transfer_id=tid, correlation_id=f"c-{tid[:8]}", source_teg_id="teg-far", source_registry_id="registry-far",
                            source_agent_id=sender, target_teg_id="teg-layer", target_registry_id="registry-near",
                            target_agent_id=receiver, amount=Decimal(amount), status=status, role=role, memo=memo,
                            credit_transaction_id=credit_tx, initiated_at=at(minute), completed_at=at(minute),
                            expires_at=at(minute + 5))


def seed():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        db.add_all([
            _row(ARRIVED, S, R, M, 1, credit_tx="credit-1"),                                   # arrived, with its credit leg
            _row("t-no-credit", S, R, M, 2),                                                    # arrived, no credit leg on the row
            _row("t-source-role", S, R, M, 3, role="source"),                                   # the sending side's record
            _row("t-prepared", S, R, M, 4, status=CrossTEGTransferStatus.PREPARED),             # prepared, not credited
            _row("t-failed", S, R, M, 5, status=CrossTEGTransferStatus.FAILED),
            _row("t-other-receiver", S, OTHER, M, 6),
            _row("t-other-sender", X, R, M, 7),
            _row("t-other-memo", S, R, f"fxroute:{RID}:egress", 8),
            _row("t-outside", S, R, M, 400),                                                    # outside the window
        ] + [_row(f"cap-{i:03d}", S, OTHER, "cap", 20 + i / 10) for i in range(101)])
        db.commit()
    finally:
        db.close()
    with engine.begin() as c:
        c.execute(text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, fee_amount, status, "
                       "transaction_type, timestamp) VALUES ('credit-1', :r, :r, 99.5, 0.5, CAST('completed' AS transactionstatus), "
                       "'cross_teg_receive', :ts)"), {"r": R, "ts": at(1)})


def read(**kw):
    db = SessionLocal()
    try:
        return fr.forensic_arrived(fr.ArrivedRequest(**kw), True, db)
    finally:
        db.close()


def window(**kw):
    return dict(receiver=R, since=at(-30), until=at(60), **kw)


def test_a_transfer_is_read_by_its_id_with_what_its_credit_leg_booked():
    out = read(transfer_ids=[ARRIVED])
    assert len(out["arrived"]) == 1, out
    a = out["arrived"][0]
    assert (a["transfer_id"], a["sender"], a["receiver"], Decimal(a["amount"]), Decimal(a["credited"]), Decimal(a["fee"]), a["memo"]) == \
        (ARRIVED, S, R, Decimal("100"), Decimal("99.5"), Decimal("0.5"), M), a
    assert out["truncated"] is False


def test_only_a_completed_receiving_row_arrived():
    out = read(transfer_ids=["t-source-role", "t-prepared", "t-failed", "no-such-transfer", "t-no-credit"])
    assert [a["transfer_id"] for a in out["arrived"]] == ["t-no-credit"], out
    assert out["arrived"][0]["credited"] is None and out["arrived"][0]["fee"] is None      # the row names no credit leg: the reader sees that


def test_a_receiver_is_read_in_its_window_by_sender_and_memo():
    ids = lambda **kw: [a["transfer_id"] for a in read(**window(**kw))["arrived"]]          # noqa: E731
    assert ids() == [ARRIVED, "t-no-credit", "t-other-sender", "t-other-memo"], ids()
    assert ids(sender=S) == [ARRIVED, "t-no-credit", "t-other-memo"]
    assert ids(memos=[M]) == [ARRIVED, "t-no-credit", "t-other-sender"]
    assert ids(sender=S, memos=[M]) == [ARRIVED, "t-no-credit"]
    assert ids(sender=X, memos=[f"fxroute:{RID}:egress"]) == []
    out = read(receiver=R, since=at(300), until=at(500))
    assert [a["transfer_id"] for a in out["arrived"]] == ["t-outside"]


def test_by_id_and_by_receiver_answer_each_row_once():
    out = read(transfer_ids=[ARRIVED], **window(memos=[M]))
    assert [a["transfer_id"] for a in out["arrived"]] == [ARRIVED, "t-no-credit", "t-other-sender"], out


def _plan():
    with engine.begin() as c:
        c.exec_driver_sql("SET LOCAL enable_seqscan = off")
        c.exec_driver_sql("ANALYZE cross_teg_transfers")
        return "\n".join(r[0] for r in c.execute(text(
            "EXPLAIN SELECT " + fr.ARRIVED_COLUMNS + " " + fr.ARRIVED_FROM +
            "AND c.target_agent_id = :r AND c.initiated_at >= :a AND c.initiated_at <= :b "
            "AND (CAST(:s AS text) IS NULL OR c.source_agent_id = CAST(:s AS text)) "
            "AND (cardinality(CAST(:m AS text[])) = 0 OR c.memo = ANY(CAST(:m AS text[]))) ORDER BY c.initiated_at, c.transfer_id LIMIT :n"),
            {"r": R, "a": at(-30), "b": at(60), "s": None, "m": [], "n": 101}))


def test_the_receiver_read_goes_through_an_index_on_the_receiver_never_a_table_scan():
    plan = _plan()                                                  # on a table this small the planner takes either receiver index
    assert "Seq Scan on cross_teg_transfers" not in plan, plan
    cond = next(l for l in plan.splitlines() if "Index Cond" in l and "target_agent_id" in l)
    assert "Index Scan using" in plan and ("idx_cross_teg_target" in plan or "ix_cross_teg_transfers_target_agent_id" in plan), plan
    assert cond.count("target_agent_id") == 1, plan


def test_the_cap_is_named():
    out = read(receiver=OTHER, since=at(10), until=at(60), memos=["cap"])
    assert len(out["arrived"]) == fr.ARRIVED_LIMIT == 100 and out["truncated"] is True and out["limit"] == 100, len(out["arrived"])
    assert out["arrived"][0]["transfer_id"] == "cap-000" and out["arrived"][-1]["transfer_id"] == "cap-099"


def test_a_request_is_checked_before_any_read():
    for kw in ({}, {"sender": S}, {"memos": [M]}, {"receiver": R}, {"receiver": R, "since": at(0), "until": at(0)},
               {"receiver": R, "since": at(0), "until": at(60 * 24 * 32)}, {"transfer_ids": [""]}, {"transfer_ids": ["x" * 37]},
               {"transfer_ids": ["a"] * 1 + [f"t{i}" for i in range(50)]}, {"receiver": R, "since": at(0), "memos": [""]},
               {"receiver": R, "since": at(0), "memos": [f"m{i}" for i in range(11)]}):
        try:
            fr.ArrivedRequest(**kw)
        except ValueError:
            continue
        raise AssertionError(f"{kw} was taken as a request")
    assert fr.ArrivedRequest(transfer_ids=["a"]).transfer_ids == ["a"]
    assert fr.ArrivedRequest(receiver=R, since=at(0), until=at(60 * 24 * 31)).receiver == R


def test_the_arrived_read_runs_in_the_read_only_transaction():
    seen = []
    db = SessionLocal()
    orig = db.execute

    def recording(stmt, *a, **k):
        seen.append(str(stmt))
        return orig(stmt, *a, **k)

    db.execute = recording
    try:
        fr.forensic_arrived(fr.ArrivedRequest(transfer_ids=[ARRIVED], **window()), True, db)
    finally:
        db.rollback()
        db.close()
    assert seen[0] == "SET TRANSACTION READ ONLY" and seen[1].startswith("SET LOCAL statement_timeout"), seen[:2]
    assert sum("FROM cross_teg_transfers" in s for s in seen[2:]) == 2, seen
    assert not any(s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for s in seen), seen


def _store_and_protocol():
    def factory():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()
    return CoordinationStore(factory, "teg-layer"), CrossTEGTransferProtocol("teg-layer", factory)


def _prepare_data(tid):
    return {"correlation_id": f"fxroute-{tid[:8]}", "source_teg_id": "teg-far", "source_registry_id": "registry-far",
            "source_agent_id": S, "target_registry_id": "registry-near", "target_agent_id": R, "amount": "100", "currency": "TEG",
            "memo": M, "expires_at": at(5).isoformat()}


def _target_row(tid):
    with engine.begin() as c:
        return c.execute(text("SELECT source_agent_id, source_registry_id, memo, status, amount FROM cross_teg_transfers "
                              "WHERE transfer_id = :t AND role = 'target'"), {"t": tid}).fetchone()


def test_the_prepare_keeps_the_memo_and_the_commit_keeps_it_with_the_account_the_units_came_from():
    tid = "11111111-2222-3333-4444-555555555555"
    store, protocol = _store_and_protocol()
    store.save_target_coordination(tid, _prepare_data(tid))
    row = _target_row(tid)
    assert (row.source_agent_id, row.memo) == (S, M), row
    request = TransferAcceptRequest(transfer_id=tid, correlation_id=f"fxroute-{tid[:8]}", source_teg_id="teg-far", amount=Decimal("100"),
                                    recipient_agent_id=R, authorization_token="x", source_agent_id=S, memo=M)
    done = asyncio.run(protocol.accept_transfer(request))
    assert done.accepted, done
    row = _target_row(tid)
    assert (row.source_agent_id, row.memo, str(row.status).lower().endswith("completed")) == (S, M, True), row
    assert row.source_registry_id == "registry-far", row                                   # what the prepare knew is not reset either
    out = read(transfer_ids=[tid])
    assert [(a["sender"], a["receiver"], a["memo"], Decimal(a["credited"])) for a in out["arrived"]] == [(S, R, M, Decimal("99.5"))], out


def test_a_commit_that_comes_without_the_source_still_keeps_what_the_prepare_row_held():
    tid = "11111111-2222-3333-4444-666666666666"
    store, protocol = _store_and_protocol()
    store.save_target_coordination(tid, _prepare_data(tid))
    request = TransferAcceptRequest(transfer_id=tid, correlation_id="c", source_teg_id="teg-far", amount=Decimal("100"),
                                    recipient_agent_id=R, authorization_token="x")
    assert asyncio.run(protocol.accept_transfer(request)).accepted
    row = _target_row(tid)
    assert (row.source_agent_id, row.memo) == (S, M), row


def test_a_commit_with_no_prepare_row_names_what_it_was_given_and_unknown_for_the_rest():
    tid = "11111111-2222-3333-4444-777777777777"
    _, protocol = _store_and_protocol()
    request = TransferAcceptRequest(transfer_id=tid, correlation_id="c", source_teg_id="teg-far", amount=Decimal("100"),
                                    recipient_agent_id=R, authorization_token="x", memo="m" * 600)
    assert asyncio.run(protocol.accept_transfer(request)).accepted
    row = _target_row(tid)
    assert (row.source_agent_id, row.source_registry_id, row.memo) == ("unknown", "unknown", "m" * 500), row


def test_an_unknown_source_is_never_kept_over_a_known_one():
    tid = "11111111-2222-3333-4444-888888888888"
    store, protocol = _store_and_protocol()
    data = _prepare_data(tid)
    data["source_agent_id"] = "unknown"
    store.save_target_coordination(tid, data)
    request = TransferAcceptRequest(transfer_id=tid, correlation_id="c", source_teg_id="teg-far", amount=Decimal("100"),
                                    recipient_agent_id=R, authorization_token="x", source_agent_id=S)
    assert asyncio.run(protocol.accept_transfer(request)).accepted
    assert _target_row(tid).source_agent_id == S
    tid2 = "11111111-2222-3333-4444-999999999999"                                          # and the other way round: the commit says unknown
    store.save_target_coordination(tid2, _prepare_data(tid2))
    request = TransferAcceptRequest(transfer_id=tid2, correlation_id="c", source_teg_id="teg-far", amount=Decimal("100"),
                                    recipient_agent_id=R, authorization_token="x", source_agent_id="unknown")
    assert asyncio.run(protocol.accept_transfer(request)).accepted
    assert _target_row(tid2).source_agent_id == S


TESTS = [
    test_a_transfer_is_read_by_its_id_with_what_its_credit_leg_booked,
    test_only_a_completed_receiving_row_arrived,
    test_a_receiver_is_read_in_its_window_by_sender_and_memo,
    test_by_id_and_by_receiver_answer_each_row_once,
    test_the_receiver_read_goes_through_an_index_on_the_receiver_never_a_table_scan,
    test_the_cap_is_named,
    test_a_request_is_checked_before_any_read,
    test_the_arrived_read_runs_in_the_read_only_transaction,
    test_the_prepare_keeps_the_memo_and_the_commit_keeps_it_with_the_account_the_units_came_from,
    test_a_commit_that_comes_without_the_source_still_keeps_what_the_prepare_row_held,
    test_a_commit_with_no_prepare_row_names_what_it_was_given_and_unknown_for_the_rest,
    test_an_unknown_source_is_never_kept_over_a_known_one,
]


def _alarm(signum, frame):
    raise TimeoutError("test took longer than 60 s")


def _cleanup():
    try:
        Base.metadata.drop_all(engine)
    except Exception as e:  # noqa: BLE001
        print(f"cleanup: {type(e).__name__}: {str(e)[:160]}")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    try:
        seed()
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
    finally:
        _cleanup()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
