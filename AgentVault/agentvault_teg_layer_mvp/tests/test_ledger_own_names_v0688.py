"""V0688 88-LN, the ledger's side: who books on it, what a refund takes from the record, and which names it gives no token for.

1. The local legs (lock-async, credit-async, credit-async-bulk, refund-async, reverse-async, accept) admit this TEG's OWN identities, the
   relation the lock and unlock routes have used since V0682 (core/internal_auth.own_frame_caller_ok), no longer every identity of its
   trust domain: an operator's identity shares its frame's domain and booked on the frame's ledger. CROSS_TEG_LOCAL_LEG_SOURCES still widens.
2. treasury-fund: an operator's treasury takes funding from its frame's /service/ identity only (not a sibling operator, not its own
   identities); a frame's treasury still takes its own domain, because an operator purge's drain credits the frame from the operator's TEG.
3. refund-async refunds the account and the amount of the stored lock, never the request's (the body is only compared).
4. POST /auth/token gives no token for a name of the ledger's own (fee collector, treasury, mint, teg:system:) nor for a developer's wallet
   unless the exchange JWT says the wallet's door asks.

Runner style (python tests/test_ledger_own_names_v0688.py) for the CI job's "<passed>/<total> passed"; needs a throwaway DATABASE_URL (the
refund scenarios write to a real Postgres, never a production schema).
"""
import os
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AVTP_SYSTEM_API_KEY", "ci-dummy-0123456789abcdef0123456789abcdef")
os.environ.setdefault("TEG_TOKEN_SIGNING_KEY", "ci-dummy-0123456789abcdef0123456789abcdef")
os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")
OWN = "eu.test"
os.environ["SPIRE_TRUST_DOMAIN"] = OWN
os.environ["TRUSTED_SPIFFE_DOMAINS"] = OWN
os.environ["TEG_MTLS_REQUIRED"] = "true"
os.environ["CROSS_TEG_PEER_INBOUND_LIMIT_MODE"] = "off"
for _name in ("CROSS_TEG_PARTNER_RULE_MODE", "CROSS_TEG_LOCAL_LEG_SOURCES", "CROSS_TEG_TREASURY_FUND_SOURCES", "REDIS_URL",
              "TEG_ADMIN_SCOPE_MODE", "REGISTRY_JWT_SECRET", "TEG_REGISTRY_JWT_SECRET", "REGISTRY_SERVICE_TOKEN"):
    os.environ.pop(_name, None)

import jwt as pyjwt                                                                # noqa: E402
from fastapi import FastAPI                                                       # noqa: E402
from fastapi.testclient import TestClient                                         # noqa: E402
from pydantic import SecretStr                                                    # noqa: E402
from sqlalchemy import create_engine                                              # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine        # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402
from sqlalchemy.pool import NullPool                                              # noqa: E402

from src.teg_core_service.core import internal_auth as ia                         # noqa: E402
from src.teg_core_service.database.models import (                                # noqa: E402
    Base, AgentTEGProfile, CrossTEGTransfer, CrossTEGTransferStatus,
)
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
import src.teg_core_service.database.db_session as db_session                     # noqa: E402
import src.teg_core_service.redis_client as rc                                    # noqa: E402
import src.teg_core_service.core.cross_teg.partner_cache as pc                    # noqa: E402
import src.teg_core_service.api.cross_teg_router as r                             # noqa: E402
from src.teg_core_service.api.v1 import endpoints_auth as ea                      # noqa: E402

PEER = "asia.test"
FRAME_TEG = f"spiffe://{OWN}/service/teg-layer"
FRAME_REGISTRY = f"spiffe://{OWN}/service/eu-registry"
OP_TEG = f"spiffe://{OWN}/operator/lisbon/svid-writer"
OP_REGISTRY = f"spiffe://{OWN}/operator/lisbon/registry"
SIBLING = f"spiffe://{OWN}/operator/porto/registry"
PEER_REGISTRY = f"spiffe://{PEER}/service/asia-registry"


def _is(spiffe):
    os.environ["TEG_OWN_SPIFFE_ID"] = spiffe


# ------------------------------------------------------------------------------------------------ who books
def test_a_frames_local_legs_take_its_own_service_identities_and_no_operator():
    _is(FRAME_TEG)
    assert ia.local_leg_caller_ok(FRAME_REGISTRY) and ia.local_leg_caller_ok(FRAME_TEG)
    assert not ia.local_leg_caller_ok(OP_REGISTRY) and not ia.local_leg_caller_ok(OP_TEG)
    assert not ia.local_leg_caller_ok(PEER_REGISTRY)
    assert not ia.local_leg_caller_ok("shared-key") and not ia.local_leg_caller_ok(None) and not ia.local_leg_caller_ok("")


def test_an_operators_local_legs_take_its_own_identities_and_no_sibling_and_not_the_frame():
    _is(OP_TEG)
    assert ia.local_leg_caller_ok(OP_REGISTRY) and ia.local_leg_caller_ok(OP_TEG)
    assert not ia.local_leg_caller_ok(SIBLING)
    assert not ia.local_leg_caller_ok(FRAME_REGISTRY)
    assert not ia.local_leg_caller_ok(PEER_REGISTRY)


def test_the_sources_still_widen_by_domain_or_exact_id():
    _is(FRAME_TEG)
    os.environ["CROSS_TEG_LOCAL_LEG_SOURCES"] = f"spiffe://{OP_REGISTRY[len('spiffe://'):]},spiffe://{PEER}/service/asia-registry"
    try:
        assert ia.local_leg_caller_ok(OP_REGISTRY) and ia.local_leg_caller_ok(PEER_REGISTRY)
        assert not ia.local_leg_caller_ok(SIBLING)
        os.environ["CROSS_TEG_LOCAL_LEG_SOURCES"] = OWN
        assert ia.local_leg_caller_ok(SIBLING)          # a trust domain named by the operator of the TEG is a source as before
    finally:
        os.environ.pop("CROSS_TEG_LOCAL_LEG_SOURCES", None)


def test_treasury_fund_an_operators_treasury_takes_its_frames_service_identity_only():
    _is(OP_TEG)
    assert ia.treasury_fund_source_ok(FRAME_TEG) and ia.treasury_fund_source_ok(FRAME_REGISTRY)
    assert not ia.treasury_fund_source_ok(SIBLING) and not ia.treasury_fund_source_ok(OP_REGISTRY) and not ia.treasury_fund_source_ok(OP_TEG)
    assert not ia.treasury_fund_source_ok(PEER_REGISTRY) and not ia.treasury_fund_source_ok("shared-key") and not ia.treasury_fund_source_ok(None)


def test_treasury_fund_a_frames_treasury_keeps_its_domain_for_an_operators_drain():
    _is(FRAME_TEG)
    assert ia.treasury_fund_source_ok(OP_TEG) and ia.treasury_fund_source_ok(FRAME_REGISTRY)
    assert not ia.treasury_fund_source_ok(PEER_REGISTRY)


def test_treasury_fund_a_configured_source_is_read_as_before():
    _is(OP_TEG)
    os.environ["CROSS_TEG_TREASURY_FUND_SOURCES"] = f"{PEER}"
    try:
        assert ia.treasury_fund_source_ok(PEER_REGISTRY) and not ia.treasury_fund_source_ok(FRAME_TEG)
    finally:
        os.environ.pop("CROSS_TEG_TREASURY_FUND_SOURCES", None)


# ------------------------------------------------------------------------------------------------ the names /auth/token refuses
KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90"   # a SHAPE (64 hex), not a secret
AGENT = f"did:theprotocol:{OWN}:7f3e2c1a-0000-4000-8000-000000000001"
CREATED = []
AUTH_APP = FastAPI()
AUTH_APP.include_router(ea.router, prefix="/api/v1/auth")
AUTH_APP.dependency_overrides[ea.get_db] = lambda: None
ea.AgentCRUD.get_or_create = staticmethod(lambda db, agent_id: CREATED.append(agent_id))
AUTH = TestClient(AUTH_APP)


def _exchange(agent, **claims):
    ea.settings.registry_jwt_secret = SecretStr(KEY)
    body = {"sub": "registry", "iss": "agentvault-registry", "exp": int(time.time()) + 300, "purpose": "teg_token_exchange",
            "agent_id": agent, **claims}
    return AUTH.post("/api/v1/auth/token", json={"agent_id": agent, "registry_jwt": pyjwt.encode(body, KEY, algorithm="HS256")})


def test_control_an_agent_gets_its_token():
    CREATED.clear()
    res = _exchange(AGENT)
    assert res.status_code == 200 and res.json()["access_token"], res.text[:200]
    assert CREATED == [AGENT]


def test_a_name_of_the_ledger_gets_no_token_and_no_profile():
    for name in ("teg:system:fee_collector", "teg:system:cross_frame_escrow", "did:teg:treasury", "fee_collector", "treasury", "mint",
                 "mint_authority", "system", "TEG:SYSTEM:Treasury"):
        CREATED.clear()
        res = _exchange(name)
        assert res.status_code == 403 and "token_refused" in res.text, (name, res.status_code, res.text[:200])
        assert CREATED == [], name


def test_a_developers_wallet_gets_no_token_unless_its_own_door_asks():
    wallet = "did:theprotocol:person_at_example_dot_org"
    CREATED.clear()
    res = _exchange(wallet)
    assert res.status_code == 403 and "wallet" in res.text, res.text[:200]
    assert CREATED == []
    res = _exchange(wallet, wallet_door="yes")          # only the boolean true counts
    assert res.status_code == 403, res.text[:200]
    res = _exchange(wallet, wallet_door=True)
    assert res.status_code == 200 and CREATED == [wallet], (res.status_code, res.text[:200])


# ------------------------------------------------------------------------------------------------ refund-async
_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)
_ASYNC = sync_engine_url(_raw).replace("postgresql+psycopg2://", "postgresql://", 1).replace("postgresql://", "postgresql+asyncpg://", 1)
db_session.AsyncSessionLocal = async_sessionmaker(
    create_async_engine(_ASYNC, poolclass=NullPool, connect_args={"statement_cache_size": 0}), expire_on_commit=False)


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


rc.get_redis = _get_redis
pc.get_redis = _get_redis
CALLER = {"who": FRAME_REGISTRY}
r._extract_spiffe_from_header = lambda req: CALLER["who"]
APP = FastAPI()
APP.include_router(r.router)
CLIENT = TestClient(APP, raise_server_exceptions=False)

SENDER = "did:theprotocol:refund-sender"
BYSTANDER = "did:theprotocol:refund-bystander"
T = "xfer-refund-stored-1"


def seed(status=CrossTEGTransferStatus.FUNDS_LOCKED, row=True):
    """A lock of 10 this TEG booked: the sender gave 10 and holds 90; a bystander holds 100."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        for aid, bal in ((SENDER, "90"), (BYSTANDER, "100")):
            db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(bal), audited_balance=Decimal(bal), locked_balance=Decimal("0"),
                                   wrapped_balance=Decimal("0"), reputation_score=0, account_status="active"))
        if row:
            now = datetime.now(timezone.utc)
            db.add(CrossTEGTransfer(transfer_id=T, correlation_id=T, source_teg_id=r.settings.teg_id, source_registry_id="unknown",
                                    source_agent_id=SENDER, target_teg_id="teg-asia", target_registry_id="unknown",
                                    target_agent_id="did:theprotocol:far-receiver", amount=Decimal("10"), status=status, role="source",
                                    expires_at=now + timedelta(minutes=5)))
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


def refund(**body):
    return CLIENT.post("/api/v1/cross-teg/refund-async", json={"transfer_id": T, **body}, headers={"Authorization": "Bearer x"})


def assert_refunded_from_the_row(res, before):
    assert res.status_code == 200, (res.status_code, res.text[:300])
    d = res.json()
    assert d["status"] == "refunded" and Decimal(d["amount"]) == Decimal("10"), d
    after = balances()
    assert after[SENDER] == Decimal("100") and after[BYSTANDER] == before[BYSTANDER] == Decimal("100"), after
    assert row_status() == "failed"


def test_a_request_naming_another_account_and_amount_refunds_the_stored_lock():
    _is(FRAME_TEG)
    CALLER["who"] = FRAME_REGISTRY
    seed()
    before = balances()
    assert_refunded_from_the_row(refund(sender_did=BYSTANDER, amount="50"), before)


def test_a_request_without_account_or_amount_refunds_the_stored_lock():
    _is(FRAME_TEG)
    CALLER["who"] = FRAME_REGISTRY
    seed()
    before = balances()
    assert_refunded_from_the_row(refund(), before)


def test_control_a_request_that_matches_the_row_refunds_as_before_and_a_second_one_moves_nothing():
    _is(FRAME_TEG)
    CALLER["who"] = FRAME_REGISTRY
    seed()
    before = balances()
    assert_refunded_from_the_row(refund(sender_did=SENDER, amount="10"), before)
    once = balances()
    res = refund(sender_did=SENDER, amount="10")
    assert res.status_code == 200 and res.json()["status"] == "already_refunded", res.text[:200]
    assert balances() == once


def test_an_unknown_transfer_refunds_nothing():
    _is(FRAME_TEG)
    CALLER["who"] = FRAME_REGISTRY
    seed(row=False)
    before = balances()
    res = refund(sender_did=SENDER, amount="10")
    assert res.status_code == 404, (res.status_code, res.text[:200])
    assert balances() == before


def test_an_operators_identity_is_refused_at_the_frames_refund_and_nothing_moves():
    _is(FRAME_TEG)
    CALLER["who"] = OP_REGISTRY
    seed()
    before = balances()
    res = refund(sender_did=SENDER, amount="10")
    assert res.status_code == 403 and "cross_teg_local_leg_refused" in res.text, (res.status_code, res.text[:200])
    assert balances() == before and row_status() == "funds_locked"
    CALLER["who"] = FRAME_REGISTRY


TESTS = [
    test_a_frames_local_legs_take_its_own_service_identities_and_no_operator,
    test_an_operators_local_legs_take_its_own_identities_and_no_sibling_and_not_the_frame,
    test_the_sources_still_widen_by_domain_or_exact_id,
    test_treasury_fund_an_operators_treasury_takes_its_frames_service_identity_only,
    test_treasury_fund_a_frames_treasury_keeps_its_domain_for_an_operators_drain,
    test_treasury_fund_a_configured_source_is_read_as_before,
    test_control_an_agent_gets_its_token,
    test_a_name_of_the_ledger_gets_no_token_and_no_profile,
    test_a_developers_wallet_gets_no_token_unless_its_own_door_asks,
    test_a_request_naming_another_account_and_amount_refunds_the_stored_lock,
    test_a_request_without_account_or_amount_refunds_the_stored_lock,
    test_control_a_request_that_matches_the_row_refunds_as_before_and_a_second_one_moves_nothing,
    test_an_unknown_transfer_refunds_nothing,
    test_an_operators_identity_is_refused_at_the_frames_refund_and_nothing_moves,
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
