"""V0689 89-HD and 89-LA: what the read of the two-phase transfers left, and the stored record of a move said in one word.

The two ledgers, the line between them and the sums are those of test_decided_move_is_carried_out_89hc.py. On top: the balance
journal's own trigger on the paying database, for what it says is still locked for a transfer.

  late       a transfer is never decided after its end time: nothing is debited and the lock is released
  failed     a record marked failed that still carries its lock is released, by what the journal says it holds
  said       the paid side answers committed for a record it completed, however the credit was booked
  home       a receiver it could not credit is refused at prepare, while nothing has moved
  abort      an abort ends the paid side's prepared record; a commit that comes after it still credits, once
  pool       the transfer route holds no database connection while the far ledger is asked
  record     arrived, on_its_way, open, nothing, no_record; for an administrator alone

Run: python tests/test_the_record_and_the_rows_89hd.py   (inside a container with the TEG deps)
"""
import asyncio
import os
import pathlib
import signal
import sys
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

os.environ["AUDITED_BALANCE_ENABLED"] = "false"
os.environ["TEG_HOME_FRAME_GUARD_ENABLED"] = "false"
os.environ.pop("REDIS_URL", None)

import httpx
from fastapi import FastAPI, Request
from sqlalchemy import text

import test_decided_move_is_carried_out_89hc as h
from src.teg_core_service.database import db_session, home_frame_resolver as hfr
from src.teg_core_service.database.models import CrossTEGTransfer, CrossTEGTransferStatus as S
from src.teg_core_service.api import cross_teg_router as router, auth_enhanced
from src.teg_core_service.core.cross_teg.messages import CrossTEGTransferResponse

PAYER, PAYEE, PAYING, PAID = h.PAYER, h.PAYEE, h.PAYING, h.PAID
JOURNAL = pathlib.Path(__file__).resolve().parents[1] / "src/teg_core_service/migrations/balance_journal.sql"
if not JOURNAL.exists():
    JOURNAL = pathlib.Path("/app/src/teg_core_service/migrations/balance_journal.sql")


def journal():
    conn = h.A.engine.raw_connection()
    try:
        cur = conn.cursor()
        cur.execute(JOURNAL.read_text())
        cur.execute("TRUNCATE balance_ledger_journal")
        conn.commit()
    finally:
        conn.close()


def stand(line_class=h.Line):
    h.stand()
    journal()
    line = line_class()
    return line, h.A.worker(line)


def past(tid):
    with h.A.engine.begin() as c:
        c.execute(text("UPDATE cross_teg_transfers SET expires_at = now() - interval '1 minute' WHERE transfer_id = :t"), {"t": tid})


def mark(tid):
    with h.A.sessions() as s:
        return s.get(CrossTEGTransfer, tid).lock_transaction_id


def sweep(coordinator):
    return asyncio.run(coordinator.sweep_expired_coordinations())


def untouched(tid):
    assert h.A.balance(PAYER) == (Decimal("100"), Decimal("0")), f"the payer: {h.A.balance(PAYER)}"
    assert h.B.balance(PAYEE)[0] == 0 and not h.A.bookings(tid), (h.B.balance(PAYEE), h.A.bookings(tid))


# ── late ──────────────────────────────────────────────────────────────
class Late(h.Line):
    """The paid ledger's answer to prepare comes after the transfer's end time."""

    async def prepare_transfer(self, transfer_id, request_data, auth_token):
        answer = await super().prepare_transfer(transfer_id, request_data, auth_token)
        past(transfer_id)
        return answer


def test_a_transfer_past_its_end_is_not_decided_and_its_lock_is_released():
    line, paying = stand(Late)
    res = h.send(paying, "hd-late")
    assert (res.success, res.error_code) == (False, "DECISION_NOT_KEPT"), (res.success, res.error_code, res.message)
    untouched("hd-late")
    assert h.A.record("hd-late") == ("compensated", "abort"), h.A.record("hd-late")
    assert line.asked == [], "the paid ledger was told to commit"


# ── failed with its mark ──────────────────────────────────────────────
class Refusing(h.Line):
    async def prepare_transfer(self, transfer_id, request_data, auth_token):
        raise ConnectionError("the paid ledger refuses")


def _ends_between_the_mark_and_the_release(tid):
    line, paying = stand(Refusing)

    async def gone(*a, **k):
        raise h.Ended()
    paying.protocol._compensate_transfer = gone
    try:
        h.send(paying, tid)
        raise AssertionError("the process went on")
    except h.Ended:
        pass
    assert h.A.record(tid) == ("failed", "abort") and mark(tid), (h.A.record(tid), mark(tid))
    assert h.A.balance(PAYER) == (Decimal("100"), Decimal("10")), h.A.balance(PAYER)
    return h.A.worker(line)


def test_a_failed_transfer_that_still_holds_its_lock_is_released_after_its_end():
    again = _ends_between_the_mark_and_the_release("hd-failed")
    assert sweep(again)["aborted"] == 0 and h.A.balance(PAYER)[1] == 10, "released before its end"
    past("hd-failed")
    stats = sweep(again)
    assert (stats["aborted"], stats["errors"]) == (1, 0), stats
    assert h.A.balance(PAYER) == (Decimal("100"), Decimal("0")), h.A.balance(PAYER)
    assert h.A.record("hd-failed")[0] == "compensated" and mark("hd-failed") is None
    assert sweep(again)["checked"] == 0, "taken a second time"


def test_a_mark_left_standing_releases_nothing_that_is_no_longer_its_own():
    """Released once and marked failed again: what else is locked on the account stays locked."""
    again = _ends_between_the_mark_and_the_release("hd-twice")
    past("hd-twice")
    assert sweep(again)["aborted"] == 1
    with h.A.engine.begin() as c:
        c.execute(text("UPDATE agent_teg_profiles SET locked_balance = 7 WHERE agent_id = :a"), {"a": PAYER})   # a stake
        c.execute(text("UPDATE cross_teg_transfers SET status = :s, lock_transaction_id = 'hd-twice' WHERE transfer_id = 'hd-twice'"),
                  {"s": S.FAILED.name})
    stats = sweep(again)
    assert (stats["aborted"], stats["errors"]) == (1, 0), stats
    assert h.A.balance(PAYER) == (Decimal("100"), Decimal("7")), f"somebody else's lock went: {h.A.balance(PAYER)}"
    assert mark("hd-twice") is None


def test_a_compensated_record_with_an_old_mark_is_left_alone():
    line, paying = stand()
    with h.A.engine.begin() as c:
        c.execute(text("UPDATE agent_teg_profiles SET locked_balance = 10 WHERE agent_id = :a"), {"a": PAYER})
    h._record("hd-old", S.COMPENSATED, datetime.now(timezone.utc) - timedelta(days=9), phase="abort", locked=True)
    assert sweep(paying)["checked"] == 0
    assert h.A.balance(PAYER) == (Decimal("100"), Decimal("10")) and mark("hd-old") == "hd-old"


# ── said again ────────────────────────────────────────────────────────
def test_a_completed_record_of_the_paid_side_is_said_and_books_nothing():
    line, paying = stand()
    line.lose = "answer"
    h.send(paying, "hd-said")
    h.open_after("hd-said", credited=True)
    with h.B.engine.begin() as c:        # the credit as a release before "one id books once" wrote it: under an id of its own
        c.execute(text("UPDATE teg_transactions SET transaction_id = 'of-an-older-release' WHERE transaction_id = 'hd-said'"))
    line.lose = None
    assert h.repeat(paying) == ["hd-said"]
    assert h.B.balance(PAYEE)[0] == Decimal("10") - h.FEE, f"credited a second time: {h.B.balance(PAYEE)}"
    assert h.A.record("hd-said") == ("completed", "done")


# ── the receiver's home ───────────────────────────────────────────────
def _guarded(home):
    saved = hfr.GUARD_ENABLED, hfr.resolve_home_frame, hfr._resolve_one_sync

    async def resolve(agent_id):
        return home
    hfr.GUARD_ENABLED, hfr.resolve_home_frame, hfr._resolve_one_sync = True, resolve, lambda agent_id: home
    return saved


def _unguarded(saved):
    hfr.GUARD_ENABLED, hfr.resolve_home_frame, hfr._resolve_one_sync = saved


def _to(tid, target):
    r = h.request(tid)
    return r.model_copy(update={"target_agent_id": target})


def test_a_receiver_of_another_home_is_refused_while_nothing_has_moved():
    line, paying = stand()
    saved = _guarded("elsewhere.example")
    try:
        res = asyncio.run(paying.coordinate_transfer(_to("hd-home", "did:theprotocol:stranger")))
    finally:
        _unguarded(saved)
    assert (res.success, res.error_code) == (False, "REMOTE_PREPARE_FAILED"), (res.success, res.error_code, res.message)
    untouched("hd-home")
    assert h.B.record("hd-home") is None and line.asked == []


def test_a_receiver_whose_home_is_here_and_one_with_an_account_are_prepared():
    line, paying = stand()
    saved = _guarded(hfr.LOCAL_TRUST_DOMAIN)
    try:
        res = asyncio.run(paying.coordinate_transfer(_to("hd-new", "did:theprotocol:newcomer")))
    finally:
        _unguarded(saved)
    assert res.success, res.message
    saved = _guarded("elsewhere.example")          # PAYEE has an account here: its home is not asked for
    try:
        res = h.send(paying, "hd-held")
    finally:
        _unguarded(saved)
    assert res.success, res.message


# ── an abort on the paid side ─────────────────────────────────────────
class Told(Late):
    """The paying ledger's abort reaches the paid one."""

    async def abort_transfer(self, transfer_id, reason, auth_token):
        await _aborted(self, transfer_id, reason)
        return await super().abort_transfer(transfer_id, reason, auth_token)


async def _aborted(line, tid, reason):
    await line.paid.handle_incoming_message("abort_request", {"transfer_id": tid, "reason": reason, "auth_token": "t"})


def _abort(line, tid, reason):
    asyncio.run(_aborted(line, tid, reason))


def paid(tid):
    with h.B.sessions() as s:
        r = s.get(CrossTEGTransfer, tid)
        return r.status.value, r.phase, r.error_message, r.completed_at is not None


def test_an_abort_ends_the_prepared_record_of_the_paid_side():
    line, paying = stand(Told)
    res = h.send(paying, "hd-ab")
    assert res.error_code == "DECISION_NOT_KEPT" and line.aborted == ["hd-ab"], (res.error_code, line.aborted)
    status, phase, why, ended = paid("hd-ab")
    assert (status, phase, ended) == ("failed", "abort", True) and why, paid("hd-ab")
    asyncio.run(line.paid.handle_incoming_message("prepare_request", {
        "transfer_id": "hd-ab", "data": h.request("hd-ab").model_dump(mode="json"), "auth_token": "t"}))
    assert paid("hd-ab") == ("prepared", "prepare", None, False), f"prepared anew, it keeps the old end: {paid('hd-ab')}"


def test_an_abort_that_comes_after_the_commit_changes_nothing():
    line, paying = stand()
    assert h.send(paying, "hd-after").success
    before = paid("hd-after")
    _abort(line, "hd-after", "late")
    assert paid("hd-after") == before == ("completed", "done", None, True), (before, paid("hd-after"))


def test_a_commit_after_an_abort_credits_once_and_reads_completed():
    """An abort of a first run can arrive after the second run's prepare: the paying ledger has decided, and its commit
    is taken whatever the record says."""
    line, paying = stand()
    line.lose = "request"
    h.send(paying, "hd-both")
    _abort(line, "hd-both", "of a first run")
    assert paid("hd-both")[:2] == ("failed", "abort"), paid("hd-both")
    line.lose = None
    assert h.repeat(paying) == ["hd-both"]
    assert h.B.balance(PAYEE)[0] == Decimal("10") - h.FEE, h.B.balance(PAYEE)
    assert paid("hd-both") == ("completed", "done", None, True), paid("hd-both")


# ── the route ─────────────────────────────────────────────────────────
def serving(coordinator):
    """The router as the service starts it, with this coordinator."""
    router.init_cross_teg_router(coordinator.protocol, coordinator, None)


def app(admin=None):
    api = FastAPI()
    api.include_router(router.router)

    async def who(request: Request):
        return request.headers["x-agent"]
    api.dependency_overrides[router.get_current_agent] = who
    if admin is not None:
        api.dependency_overrides[auth_enhanced.verify_admin_key] = lambda: admin
    return api


def call(api, method, path, **kw):
    async def go():
        transport = httpx.ASGITransport(app=api, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t", timeout=30) as client:
            return await client.request(method, path, **kw)
    return asyncio.run(go())


def test_the_transfer_route_holds_no_connection_while_the_far_ledger_is_asked():
    serving(stand()[1])
    held = []

    async def silent(request):
        held.append(db_session.engine.pool.checkedout())
        return CrossTEGTransferResponse(success=True, transfer_id=request.transfer_id, status="completed", message="ok",
                                        correlation_id=request.correlation_id, processing_teg_id=request.source_teg_id)

    async def nothing(*a, **k):
        return False
    saved = (router.transaction_coordinator.coordinate_transfer, router._require_target_partner, router.is_externally_blocked)
    router.transaction_coordinator.coordinate_transfer, router._require_target_partner, router.is_externally_blocked = silent, nothing, nothing
    try:
        body = h.request("hd-pool").model_copy(update={"source_teg_id": router.settings.teg_id}).model_dump(mode="json")
        answer = call(app(), "POST", "/api/v1/cross-teg/transfer", json=body, headers={"x-agent": PAYER})
    finally:
        (router.transaction_coordinator.coordinate_transfer, router._require_target_partner, router.is_externally_blocked) = saved
    assert answer.status_code == 200, (answer.status_code, answer.text[:300])
    assert held == [0], f"{held} connections held while the far ledger was asked"


def _record_of(tid):
    answer = call(app(admin=True), "GET", f"/api/v1/cross-teg/record/{tid}")
    assert answer.status_code == 200, (answer.status_code, answer.text[:300])
    body = answer.json()
    assert body["transfer_id"] == tid, body
    return body


def _said(tid):
    body = _record_of(tid)
    # where there is a record, it names the move too (90-HS)
    said = {"transfer_id", "outcome"} | (set() if body["outcome"] == "no_record" else {"receiver_did", "amount", "memo"})
    assert set(body) == said, body
    return body["outcome"]


def test_the_record_says_what_became_of_the_move():
    line, paying = stand()
    serving(paying)
    assert _said("hd-none") == "no_record"
    h.send(paying, "hd-ok")
    assert _said("hd-ok") == "arrived"
    line.lose = "request"
    h.send(paying, "hd-way")
    assert _said("hd-way") == "on_its_way"
    now = datetime.now(timezone.utc)
    for tid, status, phase in (("hd-open", S.INITIATED, "prepare"), ("hd-lock", S.FUNDS_LOCKED, None), ("hd-swept", S.SWEPT, None),
                               ("hd-nope", S.FAILED, "abort"), ("hd-back", S.COMPENSATED, "abort")):
        h._record(tid, status, now, phase=phase)
    assert [_said(t) for t in ("hd-open", "hd-lock", "hd-swept", "hd-nope", "hd-back")] == [
        "open", "open", "open", "nothing", "nothing"]
    with h.A.engine.begin() as c:
        c.execute(text("UPDATE cross_teg_transfers SET memo = 'for the parts' WHERE transfer_id = 'hd-ok'"))
    ok = _record_of("hd-ok")        # what a registry writes its own record of the move from
    assert (ok["receiver_did"], ok["amount"], ok["memo"]) == (PAYEE, "10", "for the parts"), ok


def test_a_completed_record_of_an_older_release_says_that_it_arrived():
    """It never wrote "done": where this ledger has one, a record from before it is a finished one."""
    serving(stand()[1])
    now = datetime.now(timezone.utc)
    h._record("hd-old", S.COMPLETED, now - timedelta(days=30))
    h._record("hd-first", S.COMPLETED, now - timedelta(days=7), phase="done")
    h._record("hd-open", S.COMPLETED, now - timedelta(minutes=1))
    assert (_said("hd-old"), _said("hd-open")) == ("arrived", "on_its_way")


def test_the_record_is_an_administrators_alone():
    serving(stand()[1])
    answer = call(app(), "GET", "/api/v1/cross-teg/record/hd-none")
    assert answer.status_code in (401, 403), (answer.status_code, answer.text[:200])


TESTS = [
    test_a_transfer_past_its_end_is_not_decided_and_its_lock_is_released,
    test_a_failed_transfer_that_still_holds_its_lock_is_released_after_its_end,
    test_a_mark_left_standing_releases_nothing_that_is_no_longer_its_own,
    test_a_compensated_record_with_an_old_mark_is_left_alone,
    test_a_completed_record_of_the_paid_side_is_said_and_books_nothing,
    test_a_receiver_of_another_home_is_refused_while_nothing_has_moved,
    test_a_receiver_whose_home_is_here_and_one_with_an_account_are_prepared,
    test_an_abort_ends_the_prepared_record_of_the_paid_side,
    test_an_abort_that_comes_after_the_commit_changes_nothing,
    test_a_commit_after_an_abort_credits_once_and_reads_completed,
    test_the_transfer_route_holds_no_connection_while_the_far_ledger_is_asked,
    test_the_record_says_what_became_of_the_move,
    test_a_completed_record_of_an_older_release_says_that_it_arrived,
    test_the_record_is_an_administrators_alone,
]


def _alarm(signum, frame):
    raise TimeoutError("the scenario did not end")


if __name__ == "__main__":
    h._make_paid_database()
    h.B = h.Ledger(PAID, h._URL.set(database=h._PAID_DB))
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
