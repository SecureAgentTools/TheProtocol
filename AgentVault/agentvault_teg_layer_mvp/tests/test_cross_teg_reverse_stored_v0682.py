"""V0682 82-S1: a cross-frame reverse debits the account and the amount of the stored transfer it reverses, never the
request's, and only a credit this TEG completed.

POST /api/v1/cross-teg/reverse-async undoes a credit this TEG booked for an incoming cross-frame transfer whose sender
was refunded at home. It found the stored target row by transfer_id, then debited the request's `receiver_did` by an
amount computed from the request's `amount`: a caller could point the debit at any local account and size it, and a row
whose credit never completed was reversed all the same. It now takes both from the stored row (the request's values are
only compared), refuses a row that is not a completed credit (409, nothing moves), and answers a reversed or unknown
transfer as before.

Integration test (real Postgres, the real cross-TEG router) against a THROWAWAY database (DATABASE_URL), never a
production schema; the caller is this frame's registry, the identity this frame's terminator verified under
TEG_MTLS_REQUIRED=true, injected where the router reads it. Runner style (python tests/test_cross_teg_reverse_stored_v0682.py)
for the CI job's "<passed>/<total> passed".

RED on v0681/cut3 (3ccdaaf61): the request's account is debited (a bystander loses units), a request without the
account is refused 400, and a row that is not completed is reversed; the controls (a request that matches the row, a
reversed row, an unknown transfer, a second reverse) pass on both.
"""
import os
import signal
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")
OWN = "eu.test"
os.environ["SPIRE_TRUST_DOMAIN"] = OWN
os.environ["TRUSTED_SPIFFE_DOMAINS"] = OWN
os.environ["TEG_MTLS_REQUIRED"] = "true"
os.environ["CROSS_TEG_PEER_INBOUND_LIMIT_MODE"] = "off"
for _name in ("CROSS_TEG_PARTNER_RULE_MODE", "CROSS_TEG_LOCAL_LEG_SOURCES", "REDIS_URL"):
    os.environ.pop(_name, None)

from fastapi import FastAPI                                                       # noqa: E402
from fastapi.testclient import TestClient                                         # noqa: E402
from sqlalchemy import create_engine                                              # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine        # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402
from sqlalchemy.pool import NullPool                                              # noqa: E402

from src.teg_core_service.database.models import (                                # noqa: E402
    Base, AgentTEGProfile, CrossTEGTransfer, CrossTEGTransferStatus,
)
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
import src.teg_core_service.database.db_session as db_session                     # noqa: E402
import src.teg_core_service.redis_client as rc                                    # noqa: E402
import src.teg_core_service.core.cross_teg.partner_cache as pc                    # noqa: E402
import src.teg_core_service.api.cross_teg_router as r                             # noqa: E402

FRAME_REGISTRY = f"spiffe://{OWN}/service/eu-registry"
RECIPIENT = "did:theprotocol:reverse-recipient"
BYSTANDER = "did:theprotocol:reverse-bystander"
FAR_SENDER = "did:theprotocol:asia-sender"
FEECOLL = "teg:system:fee_collector"
T = "xfer-reverse-stored-1"

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)
# NullPool: every session opens its connection in the loop that uses it, so nothing crosses TestClient's event loops.
_ASYNC = sync_engine_url(_raw).replace("postgresql+psycopg2://", "postgresql://", 1).replace(
    "postgresql://", "postgresql+asyncpg://", 1)
db_session.AsyncSessionLocal = async_sessionmaker(
    create_async_engine(_ASYNC, poolclass=NullPool, connect_args={"statement_cache_size": 0}), expire_on_commit=False)


class FakeRedis:
    """Nothing the reverse asks of Redis is stored: an empty partner hash, as a frame with no peers."""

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


rc.get_redis = _get_redis
pc.get_redis = _get_redis
r._extract_spiffe_from_header = lambda req: FRAME_REGISTRY

APP = FastAPI()
APP.include_router(r.router)
CLIENT = TestClient(APP, raise_server_exceptions=False)


def seed(status=CrossTEGTransferStatus.COMPLETED, amount="10", row=True):
    """A credit of 10 this TEG booked: the recipient got 9.95, the fee collector 0.05; a bystander holds 100."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        for aid, bal in ((RECIPIENT, "9.95"), (FEECOLL, "0.05"), (BYSTANDER, "100")):
            db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(bal), audited_balance=Decimal(bal),
                                   locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=0,
                                   account_status="active"))
        if row:
            now = datetime.now(timezone.utc)
            db.add(CrossTEGTransfer(transfer_id=T, correlation_id=T, source_teg_id="teg-asia", source_registry_id="unknown",
                                    source_agent_id=FAR_SENDER, target_teg_id=r.settings.teg_id,
                                    target_registry_id="unknown", target_agent_id=RECIPIENT, amount=Decimal(amount),
                                    status=status, role="target", completed_at=now, expires_at=now + timedelta(minutes=5)))
        db.commit()
    finally:
        db.close()


def balances():
    db = SessionLocal()
    try:
        return {p.agent_id: p.token_balance for p in db.query(AgentTEGProfile).all()}
    finally:
        db.close()


def row_status():
    db = SessionLocal()
    try:
        c = db.query(CrossTEGTransfer).filter(CrossTEGTransfer.transfer_id == T).one_or_none()
        return None if c is None else str(getattr(c.status, "value", c.status))
    finally:
        db.close()


def reverse(**body):
    return CLIENT.post("/api/v1/cross-teg/reverse-async", json={"transfer_id": T, **body},
                       headers={"Authorization": "Bearer x"})


def assert_reversed_from_the_row(res, before):
    assert res.status_code == 200, (res.status_code, res.text[:300])
    d = res.json()
    assert d["status"] == "reversed", d
    assert Decimal(d["debited_amount"]) == Decimal("9.95") and Decimal(d["fee_reversed"]) == Decimal("0.05"), d
    after = balances()
    assert after[RECIPIENT] == 0 and after[FEECOLL] == 0, after
    assert after[BYSTANDER] == before[BYSTANDER] == Decimal("100"), after
    # Conservation on this TEG: exactly the stored amount left (the sender's home refunded it), nothing else moved.
    assert sum(before.values()) - sum(after.values()) == Decimal("10"), (before, after)
    assert row_status() == "failed"


# ------------------------------------------------------------------------------------------------ the scenarios
def test_a_request_naming_another_account_and_amount_reverses_the_stored_credit():
    seed()
    before = balances()
    assert_reversed_from_the_row(reverse(receiver_did=BYSTANDER, amount="50"), before)


def test_a_request_without_account_or_amount_reverses_the_stored_credit():
    seed()
    before = balances()
    assert_reversed_from_the_row(reverse(), before)


def test_control_a_request_that_matches_the_row_reverses_as_before():
    seed()
    before = balances()
    assert_reversed_from_the_row(reverse(receiver_did=RECIPIENT, amount="10"), before)


def test_a_row_that_is_no_completed_credit_is_refused_and_nothing_moves():
    for status in (CrossTEGTransferStatus.PREPARED, CrossTEGTransferStatus.INITIATED, CrossTEGTransferStatus.SWEPT):
        seed(status=status)
        before = balances()
        res = reverse(receiver_did=RECIPIENT, amount="10")
        assert res.status_code == 409 and "not_credited" in res.text, (status, res.status_code, res.text[:200])
        assert balances() == before, status
        assert row_status() == status.value


def test_control_a_reversed_row_is_answered_and_nothing_moves():
    seed(status=CrossTEGTransferStatus.FAILED)
    before = balances()
    res = reverse(receiver_did=RECIPIENT, amount="10")
    assert res.status_code == 200 and res.json()["status"] == "already_reversed", res.text[:200]
    assert balances() == before


def test_control_an_unknown_transfer_was_never_credited_and_nothing_moves():
    seed(row=False)
    before = balances()
    res = reverse(receiver_did=RECIPIENT, amount="10")
    assert res.status_code == 200 and res.json()["status"] == "never_credited", res.text[:200]
    assert balances() == before


def test_control_a_second_reverse_moves_nothing():
    seed()
    before = balances()
    assert_reversed_from_the_row(reverse(receiver_did=RECIPIENT, amount="10"), before)
    once = balances()
    res = reverse(receiver_did=RECIPIENT, amount="10")
    assert res.status_code == 200 and res.json()["status"] == "already_reversed", res.text[:200]
    assert balances() == once


TESTS = [
    test_a_request_naming_another_account_and_amount_reverses_the_stored_credit,
    test_a_request_without_account_or_amount_reverses_the_stored_credit,
    test_control_a_request_that_matches_the_row_reverses_as_before,
    test_a_row_that_is_no_completed_credit_is_refused_and_nothing_moves,
    test_control_a_reversed_row_is_answered_and_nothing_moves,
    test_control_an_unknown_transfer_was_never_credited_and_nothing_moves,
    test_control_a_second_reverse_moves_nothing,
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
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
