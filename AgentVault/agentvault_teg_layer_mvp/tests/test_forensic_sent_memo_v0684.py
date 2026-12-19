"""V0684 84-RR: the TEG's read of the two-phase transfers one account sent under a named memo (api/v1/endpoints_forensics.py).

A two-phase transfer keeps its memo on the sending side's record only (cross_teg_transfers.memo, role "source"); an FX
route's refund leg keeps fxroute:<route>:refund there and nowhere the rows read by id or attached message can see it.
What the read must do, and never do:
  found      the records the sender sent in its window under one of the memos, each with its rows, and nothing else:
             not another sender's, not one outside the window, not another memo, not the receiving side's record
  index      the statement goes through the sender-and-time index (idx_cross_teg_source), the window inside its condition
  cap        at most 20 records per request, the cap named
  bounds     a window is checked before any read (since before until, at most two days); one to ten memos of 1 to 500
             characters; a request naming only a sender with a memo is a request
  read only  the read runs in the request's READ ONLY transaction
  message    the rows read by attached message: at most 400, the oldest, the cap named; with `booked`, agents' own
             transfers under the same text are left out before the cap (V0686)
  collector  the answer names the account this TEG's fee collector pays from (its configured address, else the default)

Integration test (real Postgres, the route function called with a real session) against a THROWAWAY database
(DATABASE_URL), never a production schema. RED on the base (fe0bba062): RowsRequest takes no sent_with_memo. The last
two tests are RED on f90ca8bd3: the read by attached message names no cap and the answer no fee collector. Runner style
(python tests/test_forensic_sent_memo_v0684.py) for the CI job's "<passed>/<total> passed".
"""
import os
import signal
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine, text                                        # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402

from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
from src.teg_core_service.database.crud import SystemConfigCRUD                   # noqa: E402
from src.teg_core_service.database.models import (                                # noqa: E402
    Base, CrossTEGTransfer, CrossTEGTransferStatus)
import src.teg_core_service.api.v1.endpoints_forensics as fr                      # noqa: E402

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)

R = "did:theprotocol:1cba7a97-router"                       # a gateway's @fx_router
O = "did:theprotocol:sandbox-a.test:origin"                 # the route's payer, on an operator
X = "did:theprotocol:sandbox-a.test:someone-else"
RID = "ff8f6708-f307-4889-8e67-f106e488b4c0"
M = f"fxroute:{RID}:refund"
T0 = datetime(2026, 10, 25, 11, 36, tzinfo=timezone.utc)
LEG = "4aca7ec2-fc55-4dc1-b092-7f28e2962019"


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _xfer(tid, sender, memo, minute, role="source", status=CrossTEGTransferStatus.COMPLETED, receiver=O):
    return CrossTEGTransfer(transfer_id=tid, correlation_id=f"fxroute-{tid[:8]}", source_teg_id="teg-layer",
                            source_registry_id="registry-sbx-alpha", source_agent_id=sender, target_teg_id="teg-layer-op",
                            target_registry_id="registry-sbxalphaop", target_agent_id=receiver, amount=Decimal("0.995"),
                            status=status, role=role, memo=memo, initiated_at=at(minute), completed_at=at(minute),
                            expires_at=at(minute + 5))


def seed():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        db.add_all([
            _xfer(LEG, R, M, 0.5),                                            # the route's refund leg
            _xfer("d-target-role", R, M, 0.6, role="target"),               # the receiving side's record
            _xfer("d-other-sender", X, M, 0.7),                              # another sender, same memo
            _xfer("d-outside", R, M, 180),                                   # the same memo, outside the window
            _xfer("d-other-route", R, "fxroute:0000:refund", 0.8),           # another route's refund
            _xfer("d-other-leg", R, f"fxroute:{RID}:ingress", 0.9),          # another leg of the same route
            _xfer("d-failed", R, M, 1.0, status=CrossTEGTransferStatus.FAILED),
        ] + [_xfer(f"cap-{i:02d}", R, "fxroute:cap:refund", 2 + i / 10) for i in range(21)])
        db.commit()
    finally:
        db.close()
    with engine.begin() as c:
        for tid, s, r, amt, ty in ((LEG, R, O, "0.995", "cross_teg_send"), ("d-failed", R, O, "0.995", "cross_teg_send"),
                                   ("d-other-sender", X, O, "0.995", "cross_teg_send")):
            c.execute(text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, "
                           "fee_amount, status, transaction_type, timestamp) VALUES "
                           "(:t, :s, :r, :a, 0, CAST('completed' AS transactionstatus), :ty, :ts)"),
                      {"t": tid, "s": s, "r": r, "a": Decimal(amt), "ty": ty, "ts": at(0.5)})


def memo_window(sender=R, since=None, until=None, memos=(M,)):
    return fr.SentWithMemo(sender=sender, since=since or at(-30), until=until or at(30), memos=list(memos))


def read(*windows, **kw):
    db = SessionLocal()
    try:
        return fr.forensic_rows(fr.RowsRequest(sent_with_memo=list(windows), **kw), True, db)
    finally:
        db.close()


def test_a_refund_leg_is_read_by_its_senders_memo_inside_the_window_with_its_row():
    out = read(memo_window())
    assert [t["transfer_id"] for t in out["sent"]] == [LEG, "d-failed"], out["sent"]
    leg = out["sent"][0]
    assert (leg["sender"], leg["receiver"], leg["receiver_registry"], Decimal(leg["amount"]), leg["status"], leg["memo"],
            leg["window"]) == (R, O, "registry-sbxalphaop", Decimal("0.995"), "completed", M, 0), leg
    assert out["sent"][1]["status"] == "failed" and out["sent_truncated"] is False
    rows = {r["transaction_id"]: r for r in out["rows"]}
    assert set(rows) == {LEG, "d-failed"}, rows
    assert (rows[LEG]["sender"], rows[LEG]["receiver"], rows[LEG]["type"]) == (R, O, "cross_teg_send"), rows[LEG]
    assert out["missing_ids"] == []
    plain = read(memo_window(), transaction_ids=["d-other-sender"])
    assert {r["transaction_id"] for r in plain["rows"]} == {LEG, "d-failed", "d-other-sender"}, plain["rows"]
    assert [t["transfer_id"] for t in plain["sent"]] == [LEG, "d-failed"]


def test_nothing_outside_the_sender_the_window_or_the_memos_is_read():
    assert read(memo_window(sender=X))["sent"][0]["transfer_id"] == "d-other-sender"
    assert [t["transfer_id"] for t in read(memo_window(since=at(170), until=at(190)))["sent"]] == ["d-outside"]
    assert read(memo_window(since=at(-30), until=at(0.4)))["sent"] == []
    both = read(memo_window(memos=(M, f"fxroute:{RID}:ingress")))
    assert [t["transfer_id"] for t in both["sent"]] == [LEG, "d-other-leg", "d-failed"], both["sent"]
    two = read(memo_window(), memo_window(sender=X))
    assert [(t["transfer_id"], t["window"]) for t in two["sent"]] == [(LEG, 0), ("d-failed", 0), ("d-other-sender", 1)]


def _plan(sql):
    with engine.begin() as c:
        c.exec_driver_sql("SET LOCAL enable_seqscan = off")
        c.exec_driver_sql("ANALYZE cross_teg_transfers")
        return "\n".join(r[0] for r in c.execute(text("EXPLAIN " + sql), {
            "s": R, "a": at(-30), "b": at(30), "m": [M], "n": fr.SENT_WITH_MEMO_LIMIT + 1}))


def test_the_read_goes_through_the_sender_and_time_index():
    plan = _plan(fr.SENT_WITH_MEMO_SQL)
    assert "idx_cross_teg_source" in plan, plan
    cond = next(l for l in plan.splitlines() if "Index Cond" in l)
    assert "source_agent_id" in cond and "initiated_at >=" in cond and "initiated_at <=" in cond, plan


def test_the_cap_is_named():
    out = read(memo_window(since=at(1), until=at(30), memos=("fxroute:cap:refund",)))
    assert len(out["sent"]) == fr.SENT_WITH_MEMO_LIMIT == 20 and out["sent_truncated"] is True, len(out["sent"])
    assert out["sent"][0]["transfer_id"] == "cap-00" and out["sent"][-1]["transfer_id"] == "cap-19"


def test_a_memo_window_is_checked_before_any_read():
    bad = ({"since": at(10), "until": at(0)}, {"since": at(0), "until": at(0)},
           {"since": at(0), "until": at(0) + timedelta(days=2, seconds=1)}, {"memos": []},
           {"memos": [f"m{i}" for i in range(11)]}, {"memos": ["x" * 501]}, {"memos": [""]}, {"sender": "ab"})
    for kw in bad:
        args = {"sender": R, "since": at(0), "until": at(30), "memos": [M], **kw}
        try:
            fr.SentWithMemo(**args)
            raise AssertionError(f"accepted {kw}")
        except ValueError:
            pass
    ok = fr.SentWithMemo(sender=R, since=at(0), until=at(0) + timedelta(days=2), memos=[M, M])
    assert ok.memos == [M]
    assert fr.RowsRequest(sent_with_memo=[ok]).sent_with_memo == [ok]
    try:
        fr.RowsRequest(sent_with_memo=[ok] * 11)
        raise AssertionError("eleven memo windows were accepted")
    except ValueError:
        pass


def test_the_memo_read_runs_in_the_read_only_transaction():
    seen = []
    db = SessionLocal()
    orig = db.execute

    def recording(stmt, *a, **k):
        seen.append(str(stmt))
        return orig(stmt, *a, **k)

    db.execute = recording
    try:
        fr.forensic_rows(fr.RowsRequest(sent_with_memo=[memo_window()]), True, db)
    finally:
        db.rollback()
        db.close()
    assert seen[0] == "SET TRANSACTION READ ONLY" and seen[1].startswith("SET LOCAL statement_timeout"), seen[:2]
    assert any("FROM cross_teg_transfers" in s for s in seen[2:]), seen
    assert not any(s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for s in seen), seen


def _insert_messages(message, n, minute):
    with engine.begin() as c:
        c.execute(text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, "
                       "fee_amount, status, transaction_type, timestamp, attached_message) VALUES "
                       "(:t, :s, :r, 1, 0, CAST('completed' AS transactionstatus), 'transfer', :ts, :m)"),
                  [{"t": f"{message[4:]}-{i:03d}", "s": X, "r": O, "ts": at(minute + i / 100), "m": message}
                   for i in range(n)])


def test_the_read_by_attached_message_keeps_the_oldest_and_names_its_cap():
    _insert_messages("ref:msg-cap", fr.ROWS_BY_MESSAGE_LIMIT + 1, 40)
    _insert_messages("ref:msg-few", 3, 60)
    out = read(attached_messages=["ref:msg-cap"])
    ids = sorted(r["transaction_id"] for r in out["rows"])
    assert len(ids) == fr.ROWS_BY_MESSAGE_LIMIT == 400 and out["messages_truncated"] is True, len(ids)
    assert (ids[0], ids[-1]) == ("msg-cap-000", "msg-cap-399"), (ids[0], ids[-1])
    few = read(attached_messages=["ref:msg-few"])
    assert len(few["rows"]) == 3 and few["messages_truncated"] is False, few
    assert "messages_truncated" not in read(transaction_ids=["msg-few-000"])


def test_agents_own_transfers_never_fill_the_read_of_what_the_teg_booked():
    """With `booked` the cap counts the TEG's own bookings alone, however many transfers carry the same text."""
    treasury, ref = SystemConfigCRUD.get_treasury_did(SessionLocal()), "ref:ctrref:c-1:hold"
    _insert_messages(ref, fr.ROWS_BY_MESSAGE_LIMIT + 1, 50)                   # X's own, all of them older than what the TEG booked
    booked = [("b-deposit", O, treasury, "treasury_contract_escrow"), ("b-payout", treasury, O, "reward_fund_contract_settle"),
              ("b-untyped", treasury, O, "transfer"), ("b-fees", "teg:system:fee_collector", O, "transfer"),
              ("b-other-source", "did:theprotocol:here:pool", O, "reward_fund_contract_settle")]
    with engine.begin() as c:
        c.execute(text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, fee_amount, status, "
                       "transaction_type, timestamp, attached_message) VALUES (:t, :s, :r, 1, 0, CAST('completed' AS transactionstatus), :k, "
                       ":ts, :m)"), [{"t": t, "s": s, "r": r, "k": k, "ts": at(100), "m": ref} for t, s, r, k in booked])
    mixed = read(attached_messages=[ref])
    assert mixed["messages_truncated"] is True and {r["sender"] for r in mixed["rows"]} == {X}, "nothing the TEG booked is in it"
    out = read(attached_messages=[ref], booked=True)
    assert out["messages_truncated"] is False and {r["transaction_id"] for r in out["rows"]} == {b[0] for b in booked}, out["rows"]
    with engine.begin() as c:
        c.execute(text("UPDATE teg_transactions SET transaction_type = 'treasury_x' WHERE attached_message = :m"), {"m": ref})
    assert read(attached_messages=[ref], booked=True)["messages_truncated"] is True, "its own cap is named too"


def test_the_rows_answer_names_the_fee_collector_its_teg_pays_from():
    assert read(transaction_ids=[LEG])["fee_collector"] == "teg:system:fee_collector"
    with engine.begin() as c:
        c.execute(text("INSERT INTO system_config (key, value) VALUES ('fee_collection_address', :v)"),
                  {"v": "did:theprotocol:sandbox-a.test:fee-collector"})
    try:
        assert read(transaction_ids=[LEG])["fee_collector"] == "did:theprotocol:sandbox-a.test:fee-collector"
        assert read(memo_window())["fee_collector"] == "did:theprotocol:sandbox-a.test:fee-collector"
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM system_config WHERE key = 'fee_collection_address'"))


TESTS = [
    test_a_refund_leg_is_read_by_its_senders_memo_inside_the_window_with_its_row,
    test_nothing_outside_the_sender_the_window_or_the_memos_is_read,
    test_the_read_goes_through_the_sender_and_time_index,
    test_the_cap_is_named,
    test_a_memo_window_is_checked_before_any_read,
    test_the_memo_read_runs_in_the_read_only_transaction,
    test_the_read_by_attached_message_keeps_the_oldest_and_names_its_cap,
    test_agents_own_transfers_never_fill_the_read_of_what_the_teg_booked,
    test_the_rows_answer_names_the_fee_collector_its_teg_pays_from,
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
