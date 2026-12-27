"""V0682 82-S1 (F2): the TEG's suspension check fails closed, writes nothing, and every route that takes a named agent's
units elsewhere asks it; deactivate and reactivate never overwrite a suspension.

Before: the check counted a suspension whose record was missing or unreadable as "not suspended", lifted an ended one
(and committed) inside the money route's own transaction, read "not suspended" whenever it could not read (the bulk
path), and only token/transfer and the bulk path asked it. Now one check (core/suspension) is asked by every route its
census names CHECKED, before anything moves; the two named exemptions (the slash's drain into the treasury, the reverse
of a credit whose sender was refunded at home) still take a suspended agent's units.

Integration test (real Postgres, the real route code) against a THROWAWAY database (DATABASE_URL), never a production
schema. The token, mover and agent handlers are called directly with a real session (as tests/test_single_transfer_idem
does); the cross-TEG legs go through FastAPI with this frame's registry as the caller, under TEG_MTLS_REQUIRED=true.
A check that cannot read is made by failing the one statement that reads the suspension's record. Runner style (python
tests/test_suspension_fail_closed_v0682.py) for the CI job's "<passed>/<total> passed".

RED on v0681/cut3 (3ccdaaf61): a suspension without its record, or with an unreadable one, moves units; an ended one is
lifted and committed by the read; a check that cannot read raises a bare error on token/transfer and lets the bulk item
through; to-system, lock-async, cross-teg/transfer and both movers move a suspended agent's units; deactivate and
reactivate overwrite "suspended". The controls (a suspended sender on token/transfer, a mover's payout to a suspended
agent, a replayed move, the two exemptions, an active sender) pass on both.
"""
import asyncio
import json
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
for _name in ("CROSS_TEG_PARTNER_RULE_MODE", "CROSS_TEG_LOCAL_LEG_SOURCES", "REDIS_URL", "TEG_LEDGER_GATE_MODE"):
    os.environ.pop(_name, None)

from fastapi import FastAPI                                                       # noqa: E402
from fastapi.testclient import TestClient                                         # noqa: E402
from sqlalchemy import create_engine, event                                       # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine        # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402
from sqlalchemy.pool import NullPool                                              # noqa: E402

from src.teg_core_service.database.models import (                                # noqa: E402
    Base, AgentTEGProfile, SystemConfig, CrossTEGTransfer, CrossTEGTransferStatus,
)
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
from src.teg_core_service.core.error_handling import TEGException                  # noqa: E402
from src.teg_core_service.database.crud import SystemConfigCRUD                   # noqa: E402
import src.teg_core_service.database.db_session as db_session                     # noqa: E402
import src.teg_core_service.redis_client as rc                                    # noqa: E402
import src.teg_core_service.core.cross_teg.partner_cache as pc                    # noqa: E402
import src.teg_core_service.api.cross_teg_router as r                             # noqa: E402
import src.teg_core_service.api.v1.endpoints_token as tok                         # noqa: E402
import src.teg_core_service.api.v1.endpoints_treasury as tr                       # noqa: E402
import src.teg_core_service.api.v1.endpoints_exchange_admin as ex                 # noqa: E402
import src.teg_core_service.api.v1.endpoints_agent as ag                          # noqa: E402
from src.teg_core_service.api.v1.schemas import (                                 # noqa: E402
    BulkTransferItem, BulkTransferRequest, TokenSystemTransferRequest, TokenTransferRequest,
)

FRAME_REGISTRY = f"spiffe://{OWN}/service/eu-registry"
SUSP = "did:theprotocol:susp-sender"            # suspended, record names an end tomorrow
MISSING = "did:theprotocol:susp-norecord"       # suspended, no record
BROKEN = "did:theprotocol:susp-badrecord"       # suspended, record unreadable
ENDED = "did:theprotocol:susp-ended"            # suspended, record ended an hour ago
FAULT = "did:theprotocol:susp-fault"            # suspended; reading its record fails (fault injected)
OK = "did:theprotocol:active-sender"
RECEIVER = "did:theprotocol:receiver"
FEECOLL = "teg:system:fee_collector"
ESCROW = ex.EXCHANGE_ESCROW_DID
RESERVE = tr._FX_RESERVE_DID

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)
_ASYNC = sync_engine_url(_raw).replace("postgresql+psycopg2://", "postgresql://", 1).replace(
    "postgresql://", "postgresql+asyncpg://", 1)
_async_engine = create_async_engine(_ASYNC, poolclass=NullPool, connect_args={"statement_cache_size": 0})
db_session.AsyncSessionLocal = async_sessionmaker(_async_engine, expire_on_commit=False)


class FaultInjected(Exception):
    pass


FAULT_ON = {"key": None}


def _fault(conn, cursor, statement, parameters, context, executemany):
    key = FAULT_ON["key"]
    if key and key in repr(parameters):
        raise FaultInjected(f"injected: the read of {key} failed")


event.listen(engine, "before_cursor_execute", _fault)
event.listen(_async_engine.sync_engine, "before_cursor_execute", _fault)


async def _noop_async(*a, **k):
    return True

tr._emit_treasury_transfer_event = _noop_async


class FakeRedis:
    async def ping(self):
        return True

    async def hgetall(self, name):
        return {}

    async def hget(self, name, key):
        return None

    async def get(self, key):
        return None

    async def sismember(self, name, value):
        return 0

    async def smembers(self, name):
        return set()


async def _get_redis():
    return FakeRedis()

rc.get_redis = _get_redis
pc.get_redis = _get_redis
r._extract_spiffe_from_header = lambda req: FRAME_REGISTRY
CALLER = {"agent": SUSP}
APP = FastAPI()
APP.include_router(r.router)
APP.dependency_overrides[r.get_current_agent] = lambda: CALLER["agent"]
CLIENT = TestClient(APP, raise_server_exceptions=False)


def _record(until: datetime) -> str:
    return json.dumps({"reason": "test suspension", "suspended_until": until.isoformat(), "duration_hours": 24})


def seed():
    FAULT_ON["key"] = None
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        treasury = SystemConfigCRUD.get_treasury_did(db)
        now = datetime.now(timezone.utc)
        rows = ((SUSP, "100", "suspended"), (MISSING, "100", "suspended"), (BROKEN, "100", "suspended"),
                (ENDED, "100", "suspended"), (FAULT, "100", "suspended"), (OK, "100", "active"),
                (RECEIVER, "0", "active"), (FEECOLL, "0", "active"), (treasury, "0", "active"),
                (ESCROW, "100", "active"), (RESERVE, "100", "active"))
        for aid, bal, status in rows:
            db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(bal), audited_balance=Decimal(bal),
                                   locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=50,
                                   account_status=status))
        for aid, value in ((SUSP, _record(now + timedelta(days=1))), (BROKEN, "not a record"),
                           (ENDED, _record(now - timedelta(hours=1))), (FAULT, _record(now + timedelta(days=1)))):
            db.add(SystemConfig(key=f"suspension_{aid}", value=value))
        db.commit()
        return treasury
    finally:
        db.close()


def balances():
    db = SessionLocal()
    try:
        return {p.agent_id: p.token_balance for p in db.query(AgentTEGProfile).all()}
    finally:
        db.close()


def status_and_record(agent):
    db = SessionLocal()
    try:
        status = db.query(AgentTEGProfile.account_status).filter(AgentTEGProfile.agent_id == agent).scalar()
        record = db.query(SystemConfig.value).filter(SystemConfig.key == f"suspension_{agent}").scalar()
        return status, record
    finally:
        db.close()


def call(fn, **kw):
    """A handler with a real session; the session is rolled back and closed as get_db would."""
    db = SessionLocal()
    try:
        return asyncio.run(fn(db=db, **kw))
    finally:
        db.rollback()
        db.close()


def refused_with(fn, status, word, **kw):
    try:
        call(fn, **kw)
    except TEGException as e:
        text = f"{e.detail} {getattr(e, 'detail_info', '')}"
        assert e.status_code == status and word in text, (e.status_code, text)
        return
    except Exception as e:  # noqa: BLE001
        raise AssertionError(f"expected {status} {word}, got {type(e).__name__}: {str(e)[:160]}")
    raise AssertionError(f"expected {status} {word}: the call succeeded")


def unchanged(before):
    after = balances()
    assert after == before, {k: (before.get(k), after.get(k)) for k in after if before.get(k) != after.get(k)}


def transfer(sender, amount="10"):
    return call(tok.transfer_tokens, request=TokenTransferRequest(receiver_agent_id=RECEIVER, amount=Decimal(amount)),
                sender_id=sender, idempotency_key=None)


# ------------------------------------------------------------------------------------------------ the scenarios
def test_control_a_suspended_sender_moves_nothing_on_a_transfer():
    seed()
    before = balances()
    refused_with(tok.transfer_tokens, 403, "suspended",
                 request=TokenTransferRequest(receiver_agent_id=RECEIVER, amount=Decimal("10")),
                 sender_id=SUSP, idempotency_key=None)
    unchanged(before)


def test_a_suspension_without_its_record_or_with_an_unreadable_one_still_refuses():
    seed()
    before = balances()
    for sender in (MISSING, BROKEN):
        refused_with(tok.transfer_tokens, 403, "suspended",
                     request=TokenTransferRequest(receiver_agent_id=RECEIVER, amount=Decimal("10")),
                     sender_id=sender, idempotency_key=None)
    unchanged(before)


def test_an_ended_suspension_no_longer_refuses_and_the_check_writes_nothing():
    seed()
    before_status = status_and_record(ENDED)
    transfer(ENDED)
    after = balances()
    assert after[ENDED] < Decimal("100") and after[RECEIVER] > 0, after
    assert status_and_record(ENDED) == before_status, "the check changed the suspension's rows"


def test_a_check_that_cannot_read_refuses_and_moves_nothing():
    seed()
    before = balances()
    FAULT_ON["key"] = f"suspension_{FAULT}"
    refused_with(tok.transfer_tokens, 503, "unreadable",
                 request=TokenTransferRequest(receiver_agent_id=RECEIVER, amount=Decimal("10")),
                 sender_id=FAULT, idempotency_key=None)
    FAULT_ON["key"] = None
    unchanged(before)


def test_the_bulk_path_fails_a_suspended_and_an_unreadable_sender_and_moves_the_rest():
    seed()
    before = balances()
    FAULT_ON["key"] = f"suspension_{FAULT}"
    items = [BulkTransferItem(sender_agent_id=s, receiver_agent_id=RECEIVER, amount="10") for s in (SUSP, FAULT, OK)]
    res = call(tok.bulk_transfer_tokens, request=BulkTransferRequest(transfers=items), is_admin=True)
    FAULT_ON["key"] = None
    by_sender = {x.sender_agent_id: x for x in res.results}
    assert by_sender[SUSP].status == "failed" and "suspended" in (by_sender[SUSP].error or "").lower(), by_sender[SUSP]
    assert by_sender[FAULT].status == "failed" and "could not read" in (by_sender[FAULT].error or ""), by_sender[FAULT]
    assert by_sender[OK].status == "completed", by_sender[OK]
    after = balances()
    assert after[SUSP] == before[SUSP] and after[FAULT] == before[FAULT], after
    assert after[OK] == before[OK] - Decimal("10") and after[RECEIVER] == Decimal("10"), after
    assert sum(after.values()) == sum(before.values())


def test_a_transfer_to_the_system_refuses_a_suspended_sender():
    seed()
    before = balances()
    for sender in (SUSP, MISSING):
        refused_with(tok.transfer_to_system, 403, "suspended",
                     request=TokenSystemTransferRequest(system_account_type="treasury", amount=Decimal("10")),
                     sender_id=sender)
    unchanged(before)


def test_the_movers_refuse_a_suspended_agent_source():
    seed()
    before = balances()
    refused_with(ex.exchange_move, 403, "suspended", is_admin=True,
                 request=ex.ExchangeMoveRequest(from_did=SUSP, to_did="@exchange_escrow", amount=Decimal("10"),
                                                reason="order", idempotency_key="exch-susp-0001"))
    refused_with(tr.fx_move, 403, "suspended", is_admin=True,
                 request=tr.FxMoveRequest(from_did=SUSP, to_did="@fx_reserve", amount=Decimal("10"),
                                          reason="swap", idempotency_key="fx-susp-00001"))
    unchanged(before)


def test_control_the_movers_pay_a_suspended_agent_out_of_their_accounts():
    seed()
    before = balances()
    call(ex.exchange_move, is_admin=True,
         request=ex.ExchangeMoveRequest(from_did="@exchange_escrow", to_did=SUSP, amount=Decimal("5"), reason="refund",
                                        idempotency_key="exch-refund-01"))
    call(tr.fx_move, is_admin=True,
         request=tr.FxMoveRequest(from_did="@fx_reserve", to_did=SUSP, amount=Decimal("5"), reason="payout",
                                  idempotency_key="fx-payout-0001"))
    after = balances()
    assert after[SUSP] == before[SUSP] + Decimal("10"), after
    assert sum(after.values()) == sum(before.values())


def test_control_a_completed_move_replays_after_the_suspension():
    seed()
    db = SessionLocal()
    try:
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == SUSP).update({"account_status": "active"})
        db.commit()
    finally:
        db.close()
    req = ex.ExchangeMoveRequest(from_did=SUSP, to_did="@exchange_escrow", amount=Decimal("10"), reason="order",
                                 idempotency_key="exch-replay-01")
    first = call(ex.exchange_move, is_admin=True, request=req)
    db = SessionLocal()
    try:
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == SUSP).update({"account_status": "suspended"})
        db.commit()
    finally:
        db.close()
    before = balances()
    again = call(ex.exchange_move, is_admin=True, request=req)
    assert again.idempotent_replay and again.transaction_id == first.transaction_id, again
    unchanged(before)


def test_the_async_lock_refuses_a_suspended_sender():
    seed()
    before = balances()
    res = CLIENT.post("/api/v1/cross-teg/lock-async", headers={"Authorization": "Bearer x"},
                      json={"transfer_id": "xfer-susp-lock-1", "sender_did": SUSP, "amount": "10",
                            "receiver_did": "did:theprotocol:far"})
    assert res.status_code == 403 and "suspended" in res.text, (res.status_code, res.text[:200])
    unchanged(before)


def test_control_the_async_lock_takes_an_active_sender():
    seed()
    res = CLIENT.post("/api/v1/cross-teg/lock-async", headers={"Authorization": "Bearer x"},
                      json={"transfer_id": "xfer-ok-lock-1", "sender_did": OK, "amount": "10",
                            "receiver_did": "did:theprotocol:far"})
    assert res.status_code == 200 and res.json()["status"] == "locked", (res.status_code, res.text[:200])
    assert balances()[OK] == Decimal("90")


def _start(source):
    CALLER["agent"] = source
    now = datetime.now(timezone.utc)
    return CLIENT.post("/api/v1/cross-teg/transfer", json={
        "transfer_id": f"xfer-start-{source[-8:]}", "correlation_id": "c", "source_teg_id": r.settings.teg_id,
        "source_registry_id": "registry-eu", "source_agent_id": source, "target_teg_id": "teg-asia",
        "target_registry_id": "registry-asia", "target_teg_url": "https://asia.test", "target_agent_id": "did:x:far",
        "amount": "10", "authorization_token": "t", "expires_at": (now + timedelta(seconds=120)).isoformat(),
        "idempotency_key": f"xfer-start-{source[-8:]}"})


def test_a_cross_frame_transfer_refuses_a_suspended_source_before_anything_else_is_asked():
    seed()
    before = balances()
    res = _start(SUSP)
    assert res.status_code == 403 and "agent_suspended" in res.text, (res.status_code, res.text[:200])
    unchanged(before)


def test_control_an_active_source_passes_the_check_and_meets_the_partner_rule():
    seed()
    res = _start(OK)
    assert res.status_code == 400 and "cross_teg_partner_refused" in res.text, (res.status_code, res.text[:200])
    assert balances()[OK] == Decimal("100")


def test_deactivate_and_reactivate_never_overwrite_a_suspension():
    seed()
    for fn, kw in ((ag.deactivate_agent, {"agent_id": SUSP, "reason": {"why": "test"}}),
                   (ag.reactivate_agent, {"agent_id": SUSP, "is_admin": True})):
        refused_with(fn, 409, "suspended", **kw)
    assert status_and_record(SUSP)[0] == "suspended"


def test_control_deactivate_and_reactivate_still_work_on_an_account_that_is_not_suspended():
    seed()
    call(ag.deactivate_agent, agent_id=OK, reason={"why": "test"})
    assert status_and_record(OK)[0] == "inactive"
    call(ag.reactivate_agent, agent_id=OK, is_admin=True)
    assert status_and_record(OK)[0] == "active"


def _drain(reason, **extra):
    call(tr.treasury_receive, is_admin=True, idempotency_key=None,
         request=tr.TreasuryReceiveRequest(source_agent_id=SUSP, amount=Decimal("10"), reason=reason,
                                           reference_id=f"drain-{reason}", **extra))


def test_a_suspended_account_pays_into_the_treasury_for_nothing_it_chose():
    for reason in ("contract_escrow", "guild_escrow", "reputation_bond", "flare_shop", "cicd_template", "canary_sweep",
                   "fee_collection"):
        seed()
        before = balances()
        try:
            _drain(reason)
        except Exception as e:  # noqa: BLE001
            assert getattr(e, "status_code", None) == 403, (reason, e)
        else:
            raise AssertionError(f"{reason} took a suspended account's units")
        assert balances() == before, reason


def test_a_sanction_the_end_of_an_account_and_a_returned_stage_still_pass():
    for reason, extra in (("dispute_slash", {}), ("enforcement_slash", {}), ("force_unstake_penalty", {}),
                          ("account_deletion_forfeit", {}), ("showcase_visitor_expired", {}), ("admin_clawback", {}),
                          ("penalty", {}), ("contract_escrow", {"returns_stage": True}), ("guild_escrow", {"returns_stage": True})):
        treasury = seed()
        before = balances()
        _drain(reason, **extra)
        after = balances()
        assert after[SUSP] == before[SUSP] - Decimal("10") and after[treasury] == before[treasury] + Decimal("10"), (reason, after)


def test_exempt_the_slash_drain_takes_a_suspended_agents_units():
    treasury = seed()
    before = balances()
    call(tr.treasury_receive, is_admin=True, idempotency_key=None,
         request=tr.TreasuryReceiveRequest(source_agent_id=SUSP, amount=Decimal("10"), reason="slash",
                                           reference_id="slash-test-1"))
    after = balances()
    assert after[SUSP] == before[SUSP] - Decimal("10") and after[treasury] == before[treasury] + Decimal("10"), after


def test_exempt_a_reverse_takes_a_suspended_receivers_credit_back():
    seed()
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        db.add(CrossTEGTransfer(transfer_id="xfer-rev-susp", correlation_id="xfer-rev-susp", source_teg_id="teg-asia",
                                source_registry_id="unknown", source_agent_id="did:x:far", target_teg_id=r.settings.teg_id,
                                target_registry_id="unknown", target_agent_id=SUSP, amount=Decimal("10"),
                                status=CrossTEGTransferStatus.COMPLETED, role="target", completed_at=now,
                                expires_at=now + timedelta(minutes=5)))
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == FEECOLL).update(
            {"token_balance": Decimal("0.05"), "audited_balance": Decimal("0.05")})
        db.commit()
    finally:
        db.close()
    before = balances()
    res = CLIENT.post("/api/v1/cross-teg/reverse-async", headers={"Authorization": "Bearer x"},
                      json={"transfer_id": "xfer-rev-susp", "receiver_did": SUSP, "amount": "10"})
    assert res.status_code == 200 and res.json()["status"] == "reversed", (res.status_code, res.text[:200])
    assert balances()[SUSP] == before[SUSP] - Decimal("9.95")


TESTS = [
    test_control_a_suspended_sender_moves_nothing_on_a_transfer,
    test_a_suspension_without_its_record_or_with_an_unreadable_one_still_refuses,
    test_an_ended_suspension_no_longer_refuses_and_the_check_writes_nothing,
    test_a_check_that_cannot_read_refuses_and_moves_nothing,
    test_the_bulk_path_fails_a_suspended_and_an_unreadable_sender_and_moves_the_rest,
    test_a_transfer_to_the_system_refuses_a_suspended_sender,
    test_the_movers_refuse_a_suspended_agent_source,
    test_control_the_movers_pay_a_suspended_agent_out_of_their_accounts,
    test_control_a_completed_move_replays_after_the_suspension,
    test_the_async_lock_refuses_a_suspended_sender,
    test_control_the_async_lock_takes_an_active_sender,
    test_a_cross_frame_transfer_refuses_a_suspended_source_before_anything_else_is_asked,
    test_control_an_active_source_passes_the_check_and_meets_the_partner_rule,
    test_deactivate_and_reactivate_never_overwrite_a_suspension,
    test_control_deactivate_and_reactivate_still_work_on_an_account_that_is_not_suspended,
    test_a_suspended_account_pays_into_the_treasury_for_nothing_it_chose,
    test_a_sanction_the_end_of_an_account_and_a_returned_stage_still_pass,
    test_exempt_the_slash_drain_takes_a_suspended_agents_units,
    test_exempt_a_reverse_takes_a_suspended_receivers_credit_back,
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
            FAULT_ON["key"] = None
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
