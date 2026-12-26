"""V0688 88-OS: whatever changes a balance reads it under the row's lock.

Each scenario runs one change of a balance beside another one of the same row, the second sent in when the first has done
its reads and is about to write. Without the lock the first writes a value computed before the second: units appear or
are lost. With it the second waits and reads what the first left.

Real routes and real Postgres (a THROWAWAY database, DATABASE_URL), sessions as the service makes them (no autoflush).
Runner style (python tests/test_every_write_is_locked_88os.py) for the CI job's "<passed>/<total> passed".
"""
import asyncio
import os
import signal
import sys
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")
OWN = "eu.test"
os.environ["SPIRE_TRUST_DOMAIN"] = OWN
os.environ["TRUSTED_SPIFFE_DOMAINS"] = OWN
os.environ["TEG_MTLS_REQUIRED"] = "true"
os.environ["CROSS_TEG_PEER_INBOUND_LIMIT_MODE"] = "off"
os.environ["AUDITED_BALANCE_ENABLED"] = "false"
os.environ["TEG_HOME_FRAME_GUARD_ENABLED"] = "false"
for _name in ("CROSS_TEG_PARTNER_RULE_MODE", "CROSS_TEG_LOCAL_LEG_SOURCES", "REDIS_URL"):
    os.environ.pop(_name, None)

from fastapi import FastAPI                                                        # noqa: E402
from fastapi.testclient import TestClient                                          # noqa: E402
from sqlalchemy import create_engine, event, func                                  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine         # noqa: E402
from sqlalchemy.orm import sessionmaker                                            # noqa: E402
from sqlalchemy.pool import NullPool                                               # noqa: E402

from src.teg_core_service.database.models import (                                 # noqa: E402
    Base, AgentTEGProfile, CrossTEGTransfer, CrossTEGTransferStatus, Stake, SystemConfig, TEGRewardDistribution, TEGTransaction,
)
from src.teg_core_service.core.db_url import sync_engine_url                       # noqa: E402
from src.teg_core_service.core.idempotency import IdempotencyRecord                # noqa: E402,F401  (its table)
import src.teg_core_service.database.db_session as db_session                      # noqa: E402
import src.teg_core_service.database.crud as crud                                  # noqa: E402
from src.teg_core_service.database.batch_writer import BatchWriter, TransferRequest  # noqa: E402
import src.teg_core_service.redis_client as rc                                     # noqa: E402
import src.teg_core_service.core.cross_teg.partner_cache as pc                     # noqa: E402
import src.teg_core_service.api.cross_teg_router as r                              # noqa: E402
import src.teg_core_service.api.v1.endpoints_tokenomics as bond                    # noqa: E402
import src.teg_core_service.api.v1.endpoints_tokenomics_enhanced as staking        # noqa: E402
import src.teg_core_service.api.v1.endpoints_treasury as treasury                  # noqa: E402
import src.teg_core_service.transfer_service_enhanced as tse                       # noqa: E402

A, B, C = "did:theprotocol:a", "did:theprotocol:b", "did:theprotocol:c"
TREASURY = "did:theprotocol:teg_system_treasury"
FEECOLL = "teg:system:fee_collector"

_url = sync_engine_url(os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"])
engine = create_engine(_url, pool_size=20)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
_async_engine = create_async_engine(
    _url.replace("postgresql+psycopg2://", "postgresql://", 1).replace("postgresql://", "postgresql+asyncpg://", 1),
    poolclass=NullPool, connect_args={"statement_cache_size": 0})
db_session.AsyncSessionLocal = async_sessionmaker(_async_engine, expire_on_commit=False, autoflush=False)


class FakeRedis:
    async def ping(self):
        return True

    async def hgetall(self, name):
        return {}

    async def hget(self, name, key):
        return None

    async def get(self, key):
        return None


async def _get_redis():
    return FakeRedis()


async def _no_event(*a, **k):
    return True


async def _first_connection():
    async with _async_engine.connect():
        pass


asyncio.run(_first_connection())   # the engine's own set-up, before two requests arrive at once
rc.get_redis = _get_redis
pc.get_redis = _get_redis
r._extract_spiffe_from_header = lambda req: f"spiffe://{OWN}/service/eu-registry"
treasury._emit_treasury_transfer_event = _no_event
tse._emit_transfer_event = _no_event
bond.verify_registry_service_token = lambda *a, **k: True

APP = FastAPI()
APP.include_router(r.router)

# ── the meeting of two writes ────────────────────────────────────────────────
_at = {"hook": None}


def _statement(conn, cursor, statement, parameters, context, executemany):
    hook = _at["hook"]
    if hook is not None:
        hook(statement)


event.listen(engine, "before_cursor_execute", _statement)
event.listen(_async_engine.sync_engine, "before_cursor_execute", _statement)


def writes(statement):
    return statement.lstrip().startswith(("UPDATE", "INSERT"))


def names(part):
    return lambda statement: part in statement


def beside(marker, first, second):
    """`first(db)` runs; when it is about to send the statement `marker` picks, `second(db)` starts in its own thread and
    session and gets 1.5 s (a row `first` holds keeps it waiting). Returns both answers, an exception as its own."""
    answers = [None, None]
    started = {}

    def run(i, call):
        db = SessionLocal()
        try:
            answers[i] = call(db)
        except BaseException as e:  # noqa: BLE001 (handed to the test)
            answers[i] = e
        finally:
            db.close()

    def hook(statement):
        if "t" not in started and threading.current_thread() is me and marker(statement):
            started["t"] = threading.Thread(target=run, args=(1, second), daemon=True)
            started["t"].start()
            started["t"].join(1.5)

    me = threading.current_thread()
    _at["hook"] = hook
    try:
        run(0, first)
        assert "t" in started, f"the first call never sent the statement waited for: {answers[0]!r:.300}"
        started["t"].join(30)
        assert not started["t"].is_alive(), "the second call did not finish"
    finally:
        _at["hook"] = None
    return answers


def at_once(marker, *calls):
    """Each call in its own thread; each waits at the statement `marker` picks until all are there, or 1.5 s."""
    cv = threading.Condition()
    arrived, seen = [], threading.local()
    answers = [None] * len(calls)

    def hook(statement):
        if not getattr(seen, "done", False) and marker(statement):
            seen.done = True
            with cv:
                arrived.append(1)
                cv.notify_all()
                cv.wait_for(lambda: len(arrived) >= len(calls), timeout=1.5)

    def run(i, call):
        try:
            answers[i] = call()
        except BaseException as e:  # noqa: BLE001
            answers[i] = e

    _at["hook"] = hook
    try:
        threads = [threading.Thread(target=run, args=(i, c), daemon=True) for i, c in enumerate(calls)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not any(t.is_alive() for t in threads), "a call did not finish"
    finally:
        _at["hook"] = None
    return answers


# ── the ledger ───────────────────────────────────────────────────────────────
def fresh(**balances):
    """a=(token, locked) and so on; the treasury and the fee collector beside them."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    rows = {TREASURY: (1000, 0), FEECOLL: (0, 0)}
    rows.update({{"a": A, "b": B, "c": C}[k]: v for k, v in balances.items()})
    for aid, (token, locked) in rows.items():
        db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(token), audited_balance=Decimal(token),
                               locked_balance=Decimal(locked), wrapped_balance=Decimal("0"), reputation_score=0,
                               account_status="active"))
    db.add(SystemConfig(key="teg_system_treasury_did", value=TREASURY))
    db.add(SystemConfig(key="fee_collection_address", value=FEECOLL))
    db.add(SystemConfig(key="teg_transfer_fee", value="0"))
    db.commit()
    db.close()


def has(agent):
    db = SessionLocal()
    try:
        p = db.get(AgentTEGProfile, agent)
        return p.token_balance, p.locked_balance
    finally:
        db.close()


def all_units():
    db = SessionLocal()
    try:
        return db.query(func.sum(AgentTEGProfile.token_balance + AgentTEGProfile.locked_balance)).scalar()
    finally:
        db.close()


def pays(sender, receiver, amount):
    return lambda db: crud.TransferService.execute_transfer(db, sender, receiver, Decimal(amount), fee_amount=Decimal("0"))


def bond_call(route, model, agent, amount):
    return lambda db: asyncio.run(route(http_request=None, request=model(agent_did=agent, amount=Decimal(amount)), db=db,
                                        service_token="t", agent_did_header=agent))


def add(*rows):
    db = SessionLocal()
    for row in rows:
        db.add(row)
    db.commit()
    db.close()


# ── the reputation bond, staking, rewards ────────────────────────────────────
def test_a_bond_lock_beside_a_transfer_of_the_same_units():
    fresh(a=(100, 0), b=(0, 0))
    lock, paid = beside(names("stake_lock"), bond_call(bond.lock_tokens, bond.TokenLockRequest, A, "100"), pays(A, B, "100"))
    assert all_units() == 1100, f"{all_units()} units where there were 1100: lock={lock!r:.120} transfer={paid!r:.120}"
    assert has(A) == (0, 100) and has(B) == (0, 0) and isinstance(paid, ValueError), (has(A), has(B), paid)


def test_a_bond_unlock_beside_money_arriving():
    fresh(a=(0, 100), b=(50, 0))
    unlocked, paid = beside(names("stake_unlock"), bond_call(bond.unlock_tokens, bond.TokenUnlockRequest, A, "100"),
                            pays(B, A, "50"))
    assert has(A) == (150, 0), (has(A), unlocked, paid)
    assert all_units() == 1150


def test_a_stake_beside_a_transfer_of_the_same_units():
    fresh(a=(100, 0), b=(0, 0))
    beside(names("stake_lock"),
           lambda db: asyncio.run(staking.stake_tokens(request=staking.StakeRequest(amount=Decimal("100")),
                                                       current_agent=A, db=db)),
           pays(A, B, "100"))
    assert all_units() == 1100, f"{all_units()} units where there were 1100"


def test_two_unstakes_of_one_stake_pay_once():
    fresh(a=(0, 100))
    add(Stake(stake_id="s1", agent_id=A, amount=Decimal("100"), is_active=True, staked_at=datetime.now(timezone.utc)))

    def unstake():
        db = SessionLocal()
        try:
            return asyncio.run(staking.unstake_tokens(request=staking.UnstakeRequest(stake_id="s1"), current_agent=A, db=db))
        finally:
            db.close()

    answers = at_once(names("stake_unlock"), unstake, unstake)
    assert has(A) == (100, 0), (has(A), answers)
    assert sum(isinstance(a, Exception) for a in answers) == 1, answers


def test_two_claims_of_one_reward_pay_once():
    fresh(a=(0, 0))
    add(TEGRewardDistribution(distribution_id="r1", agent_id=A, reward_type="x", amount=Decimal("5")))

    def claim():
        db = SessionLocal()
        try:
            return asyncio.run(staking.claim_rewards(current_agent=A, db=db))
        finally:
            db.close()

    answers = at_once(names("reward_claim"), claim, claim)
    assert has(A)[0] == 5, (has(A), answers)
    assert sum(isinstance(a, Exception) for a in answers) == 1, answers


def test_a_governance_stake_beside_a_transfer_of_the_same_units():
    fresh(a=(100, 0), b=(0, 0))
    beside(writes, lambda db: crud.StakingCRUD.create_stake(db, A, Decimal("100")), pays(A, B, "100"))
    db = SessionLocal()
    staked = db.query(func.coalesce(func.sum(Stake.amount), 0)).scalar()
    db.close()
    assert all_units() + staked == 1100, f"{all_units()} units and {staked} staked where there were 1100"


def test_two_governance_unstakes_of_one_stake_pay_once():
    fresh(a=(0, 0))
    add(Stake(stake_id="s1", agent_id=A, amount=Decimal("100"), is_active=True, staked_at=datetime.now(timezone.utc)))

    def unstake():
        db = SessionLocal()
        try:
            return crud.StakingCRUD.unstake(db, "s1", A)
        finally:
            db.close()

    answers = at_once(writes, unstake, unstake)
    assert has(A)[0] == 100, (has(A), answers)
    assert sum(isinstance(a, Exception) for a in answers) == 1, f"one of two was to be refused: {answers}"


# ── the treasury, issuance, the batch writer ─────────────────────────────────
def test_a_debit_for_another_ledger_beside_a_grant():
    fresh(b=(0, 0))
    beside(writes,
           lambda db: asyncio.run(treasury.treasury_external_debit(
               request=treasury.CrossTEGTreasuryDebitRequest(target_teg_id="x", amount=Decimal("100"), correlation_id="c1",
                                                        reason="t"), is_admin=True, db=db)),
           pays(TREASURY, B, "100"))
    assert has(TREASURY)[0] == 800, f"the treasury has {has(TREASURY)[0]} after two debits of 100 from 1000"


def test_issuance_beside_a_transfer_from_the_receiver():
    fresh(a=(100, 0), b=(0, 0))
    beside(names("teg.entry_type = 'mint'"), lambda db: crud.TransferService.execute_issuance(db, A, Decimal("50")),
           pays(A, B, "100"))
    assert has(A)[0] == 50 and has(B)[0] == 100, (has(A), has(B))
    assert all_units() == 1150


def test_a_batched_transfer_beside_a_transfer_of_the_same_units():
    fresh(a=(100, 0), b=(0, 0), c=(0, 0))

    def batched(db):
        request = TransferRequest(sender_id=A, receiver_id=B, amount=Decimal("100"), fee_amount=Decimal("0"), message=None,
                                  future=object(), loop=object())   # the writer's own loop, not used by one transfer
        out = BatchWriter._execute_single(db, request, None, crud.SystemConfigCRUD)
        db.commit()
        return out

    beside(writes, batched, pays(A, C, "100"))
    assert all_units() == 1100, f"{all_units()} units where there were 1100"


# ── the asynchronous lane ────────────────────────────────────────────────────
def post(path, **payload):
    return lambda: TestClient(APP, raise_server_exceptions=False).post(f"/api/v1/cross-teg/{path}", json=payload)


def codes(answers):
    return [getattr(a, "status_code", a) for a in answers]


def test_two_async_locks_of_the_whole_balance_take_it_once():
    fresh(a=(100, 0))
    answers = at_once(names("cross_teg_lock_async"),
                      post("lock-async", transfer_id="l1", sender_did=A, amount="100", target_teg_id="x", receiver_did=B),
                      post("lock-async", transfer_id="l2", sender_did=A, amount="100", target_teg_id="x", receiver_did=B))
    assert sorted(codes(answers)) == [200, 400], [(c, getattr(a, "text", "")[:120]) for c, a in zip(codes(answers), answers)]
    assert has(A)[0] == 0


def test_two_refunds_of_one_lock_pay_once():
    fresh(a=(0, 0))
    now = datetime.now(timezone.utc)
    add(CrossTEGTransfer(transfer_id="f1", correlation_id="f1", source_teg_id=r.settings.teg_id, source_registry_id="u",
                         source_agent_id=A, target_teg_id="x", target_registry_id="u", target_agent_id=B,
                         amount=Decimal("100"), status=CrossTEGTransferStatus.FUNDS_LOCKED, role="source",
                         expires_at=now + timedelta(minutes=5)))
    answers = at_once(names("cross_teg_refund"), post("refund-async", transfer_id="f1"), post("refund-async", transfer_id="f1"))
    assert has(A)[0] == 100, (has(A), [(a.status_code, a.text[:120]) for a in answers])
    assert codes(answers) == [200, 200]
    db = SessionLocal()
    refunds = db.query(TEGTransaction).filter(TEGTransaction.receiver_agent_id == A).count()
    db.close()
    assert refunds == 1, f"{refunds} refunds are booked for one lock"


def test_two_credits_to_one_agent_both_arrive():
    fresh(a=(0, 0))
    answers = at_once(names("cross_teg_credit"),
                      post("credit-async", transfer_id="k1", sender_did=B, receiver_did=A, amount="100", source_teg_id="x"),
                      post("credit-async", transfer_id="k2", sender_did=C, receiver_did=A, amount="100", source_teg_id="x"))
    assert codes(answers) == [200, 200], [(a.status_code, a.text[:160]) for a in answers]
    assert has(A)[0] + has(FEECOLL)[0] == 200, (has(A), has(FEECOLL))


TESTS = [
    test_a_bond_lock_beside_a_transfer_of_the_same_units,
    test_a_bond_unlock_beside_money_arriving,
    test_a_stake_beside_a_transfer_of_the_same_units,
    test_two_unstakes_of_one_stake_pay_once,
    test_two_claims_of_one_reward_pay_once,
    test_a_governance_stake_beside_a_transfer_of_the_same_units,
    test_two_governance_unstakes_of_one_stake_pay_once,
    test_a_debit_for_another_ledger_beside_a_grant,
    test_issuance_beside_a_transfer_from_the_receiver,
    test_a_batched_transfer_beside_a_transfer_of_the_same_units,
    test_two_async_locks_of_the_whole_balance_take_it_once,
    test_two_refunds_of_one_lock_pay_once,
    test_two_credits_to_one_agent_both_arrive,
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
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {str(e)[:260]}")
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
