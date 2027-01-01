"""92-UK2: a lock or a release asked again under the caller's own number moves nothing.

The ledger writes a row for every lock and release, and the row lasts for good. A caller that hands in the row's number
(`transaction_id`) can ask as often as it likes: the move is made once, a repeat is answered from the row, and a number
that stands for another move is refused (409). Without a number the routes are as they were.

The real route functions against a THROWAWAY Postgres (DATABASE_URL), sessions as the service makes them; only the
caller's certificate check is set aside. Runner style (python tests/test_move_number_92uk.py) for the CI job's
"<passed>/<total> passed".

The second part: what happens after a commit. The issue route and the payment to the system treasury never answer a refusal for
units that moved.
"""
import asyncio
import os
import sys
import threading
import uuid
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # the ledger beside this file (/app in the image)
os.environ["AUDITED_BALANCE_ENABLED"] = "false"
os.environ["TEG_HOME_FRAME_GUARD_ENABLED"] = "false"
os.environ.pop("REDIS_URL", None)

from fastapi import HTTPException                                                  # noqa: E402
from sqlalchemy import create_engine                                               # noqa: E402
from sqlalchemy.orm import sessionmaker                                            # noqa: E402

from src.teg_core_service.database.models import (                                 # noqa: E402
    AgentTEGProfile, Base, Stake, TEGTransaction,
)
from src.teg_core_service.core.db_url import sync_engine_url                       # noqa: E402
import src.teg_core_service.api.v1.endpoints_tokenomics as bond                    # noqa: E402
import src.teg_core_service.api.v1.endpoints_tokenomics_enhanced as staking        # noqa: E402
import src.teg_core_service.api.v1.endpoints_admin_enhanced as admin                 # noqa: E402
import src.teg_core_service.api.v1.endpoints_token as token                          # noqa: E402
import src.teg_core_service.api.v1.endpoints_token_jwt_svid as token_svid            # noqa: E402
import src.teg_core_service.api.v1.schemas as schemas                                # noqa: E402
from src.teg_core_service.core.error_handling import TEGException                    # noqa: E402
from src.teg_core_service.core.idempotency import IdempotencyService                 # noqa: E402
from src.teg_core_service.core.move_ids import NotKnown                              # noqa: E402
from src.teg_core_service.database.crud import TransactionCRUD                       # noqa: E402

A, B = "did:theprotocol:number-a", "did:theprotocol:number-b"

engine = create_engine(sync_engine_url(os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]), pool_size=10)
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
bond.verify_registry_service_token = lambda *a, **k: True


def fresh(balance="100", locked="0"):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = Session()
    for did in (A, B):
        db.add(AgentTEGProfile(agent_id=did, token_balance=Decimal(balance), locked_balance=Decimal(locked),
                               audited_balance=Decimal(balance), reputation_score=50))
    db.commit()
    db.close()


def held(did=A):
    db = Session()
    try:
        p = db.get(AgentTEGProfile, did)
        return (p.token_balance, p.locked_balance)
    finally:
        db.close()


def rows(kind):
    db = Session()
    try:
        return db.query(TEGTransaction).filter(TEGTransaction.transaction_type == kind).count()
    finally:
        db.close()


def call(route, **kw):
    db = Session()
    try:
        return asyncio.run(route(db=db, **kw))
    finally:
        db.close()


def lock(amount, number=None, did=A):
    return call(bond.lock_tokens, http_request=None, service_token="t", agent_did_header=did,
                request=bond.TokenLockRequest(agent_did=did, amount=Decimal(amount), transaction_id=number))


def unlock(amount, number=None, did=A):
    return call(bond.unlock_tokens, http_request=None, service_token="t", agent_did_header=did,
                request=bond.TokenUnlockRequest(agent_did=did, amount=Decimal(amount), transaction_id=number))


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
    except HTTPException as exc:
        return exc.status_code, exc.detail
    raise AssertionError("not refused")


def test_a_lock_asked_again_under_its_number_moves_nothing():
    fresh()
    number = str(uuid.uuid4())
    first = lock("60", number)
    again = lock("60", number)     # 40 are left: the answer comes from the row, not from a new balance check
    assert first.transaction_id == again.transaction_id == number, (first, again)
    assert held() == (Decimal("40"), Decimal("60")) and rows("lock") == 1, held()
    assert again.new_available_balance == Decimal("40") and again.amount == Decimal("60"), again


def test_a_release_asked_again_under_its_number_moves_nothing():
    fresh(locked="30")
    number = str(uuid.uuid4())
    first = unlock("30", number)
    again = unlock("30", number)   # nothing is locked any more: the answer comes from the row
    assert first.transaction_id == again.transaction_id == number
    assert held() == (Decimal("130"), Decimal("0")) and rows("unlock") == 1, held()


def test_a_number_that_stands_for_another_move_is_refused():
    fresh()
    number = str(uuid.uuid4())
    lock("10", number)
    status, detail = refused(lock, "20", number)
    assert status == 409 and detail["error"] == "number_used" and detail["amount"] == "10", (status, detail)
    status, detail = refused(lock, "10", number, did=B)        # another account learns no amount
    assert status == 409 and "amount" not in detail, (status, detail)
    status, detail = refused(unlock, "10", number)             # a lock's number is no release's number
    assert status == 409 and "amount" not in detail, (status, detail)
    assert held() == (Decimal("90"), Decimal("10")) and held(B) == (Decimal("100"), Decimal("0"))


def test_two_at_once_under_one_number_lock_once():
    fresh()
    number = str(uuid.uuid4())
    out, gate = [], threading.Barrier(2)

    def go():
        gate.wait()
        try:
            out.append(lock("25", number).transaction_id)
        except Exception as e:  # noqa: BLE001
            out.append(repr(e))
    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert out == [number, number], out
    assert held() == (Decimal("75"), Decimal("25")) and rows("lock") == 1, held()


def test_without_a_number_every_call_is_its_own_move():
    fresh()
    assert lock("10").transaction_id != lock("10").transaction_id
    assert held() == (Decimal("80"), Decimal("20")) and rows("lock") == 2


def stake(amount, number=None, days=None):
    return call(staking.stake_tokens, current_agent=A,
                request=staking.StakeRequest(amount=Decimal(amount), lock_period_days=days, transaction_id=number))


def unstake(stake_id, amount=None, number=None):
    return call(staking.unstake_tokens, current_agent=A, request=staking.UnstakeRequest(
        stake_id=stake_id, amount=Decimal(amount) if amount else None, transaction_id=number))


def positions():
    db = Session()
    try:
        return sorted((str(s.amount.normalize()), bool(s.is_active)) for s in db.query(Stake).all())
    finally:
        db.close()


def test_the_second_pair_of_routes_keeps_the_number_too():
    fresh()
    n1 = str(uuid.uuid4())
    first, again = stake("80", n1), stake("80", n1)
    assert first.stake_id == again.stake_id == n1 and first.transaction_id == again.transaction_id == n1
    assert held() == (Decimal("20"), Decimal("80")) and positions() == [("8E+1", True)], (held(), positions())

    n2 = str(uuid.uuid4())
    part, part_again = unstake(n1, "30", n2), unstake(n1, "30", n2)
    assert part.transaction_id == part_again.transaction_id == n2
    assert held() == (Decimal("50"), Decimal("50")) and positions() == [("5E+1", True)], (held(), positions())

    n3 = str(uuid.uuid4())
    whole = unstake(n1, None, n3)
    whole_again = unstake(n1, None, n3)     # the position is closed by now: the answer still comes from the row
    assert whole.transaction_id == whole_again.transaction_id == n3 and Decimal(whole_again.amount) == Decimal("50")
    assert held() == (Decimal("100"), Decimal("0")) and rows("unstake") == 2, held()
    status, detail = refused(unstake, n1, "1", str(uuid.uuid4()))
    assert (status, detail) == (404, "Active lock not found"), (status, detail)


class patched:
    """One attribute for the length of a block: the runner has no fixtures."""

    def __init__(self, obj, name, value):
        self.obj, self.name, self.value = obj, name, value

    def __enter__(self):
        self.before = self.obj.__dict__[self.name]
        setattr(self.obj, self.name, self.value)

    def __exit__(self, *a):
        setattr(self.obj, self.name, self.before)


def no_balance(*a, **k):
    raise RuntimeError("no connection for the balance read")


def issue(amount, key, db=None):
    return call(admin.issue_tokens, request=schemas.AdminTokenIssuanceRequest(target_agent_id=A, amount=Decimal(amount), reason="t"),
                is_admin=True, idempotency_key=key, mint_proxy_secret=None) if db is None else asyncio.run(admin.issue_tokens(
                    db=db, request=schemas.AdminTokenIssuanceRequest(target_agent_id=A, amount=Decimal(amount), reason="t"),
                    is_admin=True, idempotency_key=key, mint_proxy_secret=None))


def test_a_later_step_that_fails_does_not_turn_an_issue_into_a_refusal():
    fresh()
    key = f"issue-{uuid.uuid4()}"
    with patched(admin.AgentCRUD, "get_balance", staticmethod(no_balance)):
        first = issue("7", key)
    again = issue("7", key)
    assert first.transaction_id == again.transaction_id and first.new_target_balance == Decimal("107"), (first, again)
    assert held()[0] == Decimal("107"), held()


def test_a_finished_record_is_not_turned_into_a_failed_one():
    fresh()
    key = f"issue-{uuid.uuid4()}"
    first = issue("7", key)
    db = Session()
    try:
        IdempotencyService.mark_failed(db, key, {"error": "a later step"})
    finally:
        db.close()
    assert issue("7", key).transaction_id == first.transaction_id and held()[0] == Decimal("107"), held()


def test_an_issue_whose_commit_was_lost_and_cannot_be_read_is_not_known():
    fresh()
    key = f"issue-{uuid.uuid4()}"
    db = Session()
    real = db.commit

    def lost():
        real()
        if any(isinstance(k, str) and "move" in k for k in db.info):     # the COMMIT of the move itself
            db.commit = real
            raise RuntimeError("the answer of the COMMIT was lost")

    def unread(*a, **k):
        raise RuntimeError("the row cannot be read")
    db.commit = lost
    try:
        with patched(TransactionCRUD, "update_status", staticmethod(unread)):
            try:
                issue("7", key, db=db)
                raise AssertionError("not refused")
            except NotKnown as exc:
                assert exc.status_code == 503, exc.status_code
    finally:
        db.close()
    assert issue("7", key).new_target_balance == Decimal("107") and held()[0] == Decimal("107"), held()


def to_system(module):
    fresh()
    request = schemas.TokenSystemTransferRequest(system_account_type="treasury", amount=Decimal("5"))
    with patched(module.AgentCRUD, "get_balance", staticmethod(no_balance)):
        try:
            call(module.transfer_to_system, request=request, sender_id=A)
        except TEGException as exc:
            raise AssertionError(f"answered {exc.status_code} for units that moved")
        except HTTPException as exc:
            raise AssertionError(f"answered {exc.status_code} for units that moved")
        except RuntimeError:
            pass                # unhandled: a 500, which a caller reads as "not known"
        else:
            raise AssertionError("the balance read did not fail")
    assert held()[0] == Decimal("95"), held()


def test_a_payment_to_the_system_that_moved_is_never_answered_as_refused():
    to_system(token)
    to_system(token_svid)


def spoiled(route, spoil, **kw):
    """One call on a session that `spoil` has broken."""
    db = Session()
    try:
        spoil(db)
        return asyncio.run(route(db=db, **kw))
    finally:
        db.commit = type(db).commit.__get__(db)
        db.refresh = type(db).refresh.__get__(db)
        db.close()


def answer_lost(db, done=True):
    """The move's COMMIT goes out, is done or never runs, and its answer is lost."""
    real = db.commit

    def commit():
        if done:
            real()
        else:
            db.info.get("move_id_commit_sent", []).append(True)
        raise RuntimeError("injected: the answer of the COMMIT was lost")
    db.commit = commit


def refresh_fails(db):
    def refresh(*a, **k):
        raise RuntimeError("injected: the read after the COMMIT failed")
    db.refresh = refresh


def status_of(fn):
    try:
        return fn()
    except (TEGException, HTTPException) as exc:
        return exc.status_code


# 92-CN, after the independent read: from the COMMIT on, never a refusal
def test_a_lock_or_release_that_was_committed_is_never_answered_as_refused():
    for route, ask, kind, locked, want in (
            (bond.lock_tokens, bond.TokenLockRequest, "lock", "0", (Decimal("92"), Decimal("8"))),
            (bond.unlock_tokens, bond.TokenUnlockRequest, "unlock", "30", (Decimal("108"), Decimal("22")))):
        for how in (refresh_fails, answer_lost):
            fresh(locked=locked)
            got = status_of(lambda: spoiled(route, how, http_request=None, service_token="t", agent_did_header=A,
                                            request=ask(agent_did=A, amount=Decimal("8"))))
            assert not isinstance(got, int), f"{kind}, {how.__name__}: {got} for units that moved"
            assert (got.new_available_balance, got.new_locked_balance) == want, f"{kind}, {how.__name__}: {got}"
            assert held() == want and rows(kind) == 1, held()

        def unread(*a, **k):
            raise RuntimeError("injected: the row cannot be read")

        for done in (True, False):
            fresh(locked=locked)
            with patched(bond.move_ids, "row_of", unread):
                got = status_of(lambda: spoiled(route, lambda db: answer_lost(db, done=done), http_request=None,
                                                service_token="t", agent_did_header=A,
                                                request=ask(agent_did=A, amount=Decimal("8"))))
            assert got == 503, f"{kind}, done={done}: not known, not {got}"
            assert rows(kind) == int(done), rows(kind)


def test_an_own_transfer_that_moved_is_never_answered_as_refused():
    for module in (token, token_svid):
        fresh()
        kw = {"request": schemas.TokenTransferRequest(receiver_agent_id=B, amount=Decimal("5"), fee_amount=Decimal("0")),
              "sender_id": A}
        if module is token:
            kw["idempotency_key"] = None
        with patched(module.AgentCRUD, "get_balance", staticmethod(no_balance)):
            got = status_of(lambda: call(module.transfer_tokens, **kw))
        assert got == 500 or getattr(got, "status", None) == "completed", f"{module.__name__}: {got} for units that moved"
        assert held()[0] == Decimal("95"), held()


TESTS = [
    test_a_lock_asked_again_under_its_number_moves_nothing,
    test_a_release_asked_again_under_its_number_moves_nothing,
    test_a_number_that_stands_for_another_move_is_refused,
    test_two_at_once_under_one_number_lock_once,
    test_without_a_number_every_call_is_its_own_move,
    test_the_second_pair_of_routes_keeps_the_number_too,
    test_a_later_step_that_fails_does_not_turn_an_issue_into_a_refusal,
    test_a_finished_record_is_not_turned_into_a_failed_one,
    test_an_issue_whose_commit_was_lost_and_cannot_be_read_is_not_known,
    test_a_payment_to_the_system_that_moved_is_never_answered_as_refused,
    test_a_lock_or_release_that_was_committed_is_never_answered_as_refused,
    test_an_own_transfer_that_moved_is_never_answered_as_refused,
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
