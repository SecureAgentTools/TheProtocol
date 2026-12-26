"""V0688 88-OS: a balance that is checked and changed is the one read under the row's lock.

A session keeps the object of a row it has read, and a SELECT FOR UPDATE does not replace that object's values unless it
is asked to (populate_existing). A route that reads the treasury, keeps it, and then moves units out of it computed the
new balance from the value of before the lock: of two requests at once one debit was lost.

Real routes and real Postgres (a THROWAWAY database, DATABASE_URL), sessions as the service makes them (no autoflush);
reading again must not drop what the session has not yet written.
The requests meet just before their first row lock, so each has done its unlocked reads. Runner style
(python tests/test_locked_read_is_fresh_88os.py) for the CI job's "<passed>/<total> passed".
"""
import asyncio
import json
import os
import signal
import sys
import threading
from decimal import Decimal

sys.path.insert(0, "/app")
os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine, event, func                                  # noqa: E402
from sqlalchemy.orm import sessionmaker                                            # noqa: E402

from src.teg_core_service.database.models import Base, AgentTEGProfile, SystemConfig  # noqa: E402
from src.teg_core_service.database.row_locks import lock_profile                      # noqa: E402
from src.teg_core_service.core.db_url import sync_engine_url                       # noqa: E402
from src.teg_core_service.core.idempotency import IdempotencyRecord                # noqa: E402,F401  (its table)
import src.teg_core_service.api.v1.endpoints_treasury as ep                        # noqa: E402
import src.teg_core_service.transfer_service_enhanced as tse                       # noqa: E402

TREASURY = "did:theprotocol:teg_system_treasury"
FEECOLL = "teg:system:fee_collector"
FUNDS = Decimal("10000")

engine = create_engine(sync_engine_url(os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]), pool_size=30)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


async def _no_event(*a, **k):
    return True


ep._emit_treasury_transfer_event = _no_event
tse._emit_transfer_event = _no_event

_meet = {"barrier": None}
_seen = threading.local()


@event.listens_for(engine, "before_cursor_execute")
def _at_the_lock(conn, cursor, statement, parameters, context, executemany):
    barrier = _meet["barrier"]
    if barrier is None or getattr(_seen, "met", False):
        return
    if "FOR UPDATE" in statement and "agent_teg_profiles" in statement:
        _seen.met = True
        barrier.wait()


def fresh(*agents):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    for aid, units in [(TREASURY, FUNDS), (FEECOLL, 0)] + [(a, 0) for a in agents]:
        db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(units), audited_balance=Decimal(units),
                               locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=0,
                               account_status="active"))
    for key, value in (("teg_system_treasury_did", TREASURY), ("fee_collection_address", FEECOLL),
                       ("teg_transfer_fee", "0"), ("reward_funding_waterfall", json.dumps({"default": ["treasury"]}))):
        db.add(SystemConfig(key=key, value=value))
    db.commit()
    db.close()


def units(agent):
    db = SessionLocal()
    try:
        return db.get(AgentTEGProfile, agent).token_balance
    finally:
        db.close()


def all_units():
    db = SessionLocal()
    try:
        return db.query(func.sum(AgentTEGProfile.token_balance)).scalar()
    finally:
        db.close()


def at_once(*calls):
    """Each call in its own thread and session; they meet just before their first row lock."""
    _meet["barrier"] = threading.Barrier(len(calls), timeout=20)
    answers = [None] * len(calls)

    def run(i, call):
        db = SessionLocal()
        try:
            answers[i] = call(db)
        except BaseException as e:  # noqa: BLE001 (handed to the test)
            answers[i] = e
        finally:
            db.close()

    threads = [threading.Thread(target=run, args=(i, c), daemon=True) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(40)
    _meet["barrier"] = None
    assert not any(t.is_alive() for t in threads), "a request did not finish"
    failed = [a for a in answers if isinstance(a, BaseException)]
    assert not failed, failed[0]
    return answers


def grant(target, amount):
    return lambda db: asyncio.run(ep.treasury_transfer(
        request=ep.TreasuryTransferRequest(target_agent_id=target, amount=Decimal(amount), reason="genesis_grant"),
        is_admin=True, db=db, idempotency_key=None))


def refund(target, amount):
    return lambda db: asyncio.run(ep.reward_fund(
        request=ep.RewardFundRequest(target_agent_id=target, amount=Decimal(amount), reason="guild_refund"),
        is_admin=True, db=db, idempotency_key=None))


def test_two_first_grants_at_once_both_leave_the_treasury():
    fresh("did:a", "did:b")
    at_once(grant("did:a", "100"), grant("did:b", "100"))
    assert (units("did:a"), units("did:b")) == (100, 100)
    assert units(TREASURY) == FUNDS - 200, f"the treasury has {units(TREASURY)}, {all_units()} units where there were {FUNDS}"


def test_a_grant_beside_a_refund_out_of_the_same_account():
    fresh("did:a", "did:b")
    at_once(grant("did:a", "100"), refund("did:b", "30"))
    assert (units("did:a"), units("did:b")) == (100, 30)
    assert units(TREASURY) == FUNDS - 130, f"the treasury has {units(TREASURY)}, {all_units()} units where there were {FUNDS}"


def test_ten_grants_at_once():
    agents = [f"did:a{i}" for i in range(10)]
    fresh(*agents)
    at_once(*[grant(a, "100") for a in agents])
    assert all(units(a) == 100 for a in agents)
    assert units(TREASURY) == FUNDS - 1000, f"the treasury has {units(TREASURY)}, {all_units()} units where there were {FUNDS}"


def test_two_grants_to_one_agent_at_once_both_arrive():
    fresh("did:a")
    at_once(grant("did:a", "100"), grant("did:a", "50"))
    assert units("did:a") == 150, f"the agent has {units('did:a')}, {all_units()} units where there were {FUNDS}"
    assert units(TREASURY) == FUNDS - 150


def test_the_locking_read_brings_the_values_of_now():
    """A row this session holds was changed by another session since."""
    fresh("did:a")
    mine, other = SessionLocal(), SessionLocal()
    try:
        held = mine.get(AgentTEGProfile, "did:a")
        other.get(AgentTEGProfile, "did:a").token_balance = Decimal("70")
        other.commit()
        locked = lock_profile(mine, "did:a")
        assert locked is held and locked.token_balance == 70, locked.token_balance
    finally:
        mine.close()
        other.close()


def test_a_change_not_yet_written_survives_the_locking_read():
    """The service's sessions do not autoflush: reading again would drop the change without a word."""
    fresh("did:a")
    db = SessionLocal()
    try:
        db.get(AgentTEGProfile, "did:a").token_balance = Decimal("70")
        assert lock_profile(db, "did:a").token_balance == 70
        db.commit()
    finally:
        db.close()
    assert units("did:a") == 70


TESTS = [
    test_two_first_grants_at_once_both_leave_the_treasury,
    test_a_grant_beside_a_refund_out_of_the_same_account,
    test_ten_grants_at_once,
    test_two_grants_to_one_agent_at_once_both_arrive,
    test_the_locking_read_brings_the_values_of_now,
    test_a_change_not_yet_written_survives_the_locking_read,
]


def _alarm(signum, frame):
    raise TimeoutError("scenario exceeded 60 s (a hang is the failure)")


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
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {str(e)[:300]}")
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
