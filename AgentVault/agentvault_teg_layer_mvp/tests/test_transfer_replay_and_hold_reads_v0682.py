"""V0682 82-SM: a finished transfer answers its retry before the checks that read the account as it is now, and a funds
hold read that fails never leaves the caller's transaction unusable.

A transfer that completed answers a retry under its key (token/transfer) or under its transfer id (cross-teg/transfer)
with its stored result, also when the sender was suspended or held after it completed: the retry moves nothing, and a
new transfer is refused. Only a completed transfer of the same source answers before the checks. A check that refuses
after the key is claimed leaves the key free, also when its read failed inside the database. A funds hold read that
fails inside the database rolls back to its own savepoint: in shadow the transfer, the async lock, the batch and the
drain into the treasury go on and complete; in enforce the route refuses and moves nothing. A batch item whose
suspension read fails is failed alone, and the rest of the batch moves.

Integration test (real Postgres, the real route code) against a THROWAWAY database (DATABASE_URL), never a production
schema. Handlers are called directly with a real session, the cross-TEG legs go through FastAPI as this frame's
registry (as tests/test_funds_hold_v0682 does). A read that fails inside the database is made by renaming the table in
that one statement on its way to the server, so Postgres itself refuses it and aborts the transaction, as a real failed
read leaves it (an error raised in Python before the statement is sent would leave the transaction usable and prove
nothing here). Each such scenario asserts the renamed statement reached the server. Runner style (python
tests/test_transfer_replay_and_hold_reads_v0682.py) for the CI job's "<passed>/<total> passed".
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
os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"
for _name in ("CROSS_TEG_PARTNER_RULE_MODE", "CROSS_TEG_LOCAL_LEG_SOURCES", "REDIS_URL", "TEG_LEDGER_GATE_MODE",
              "TEG_BATCH_WRITER_ENABLED"):
    os.environ.pop(_name, None)

from fastapi import FastAPI                                                       # noqa: E402
from fastapi.testclient import TestClient                                         # noqa: E402
from prometheus_client import REGISTRY                                            # noqa: E402
from sqlalchemy import create_engine, event                                       # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine        # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402
from sqlalchemy.pool import NullPool                                              # noqa: E402

from src.teg_core_service.database.models import (                                # noqa: E402
    Base, AgentTEGProfile, SystemConfig, CrossTEGTransfer, CrossTEGTransferStatus,
)
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
from src.teg_core_service.core.error_handling import TEGException                  # noqa: E402
from src.teg_core_service.core import funds_hold as fh                            # noqa: E402
from src.teg_core_service.core import suspension as susp                          # noqa: E402
from src.teg_core_service.core.idempotency import IdempotencyRecord               # noqa: E402
from src.teg_core_service.database.crud import SystemConfigCRUD                   # noqa: E402
import src.teg_core_service.database.db_session as db_session                     # noqa: E402
import src.teg_core_service.redis_client as rc                                    # noqa: E402
import src.teg_core_service.core.cross_teg.partner_cache as pc                    # noqa: E402
import src.teg_core_service.api.cross_teg_router as r                             # noqa: E402
import src.teg_core_service.api.v1.endpoints_token as tok                         # noqa: E402
import src.teg_core_service.api.v1.endpoints_treasury as tr                       # noqa: E402
import src.teg_core_service.api.v1.endpoints_funds_hold as fhr                    # noqa: E402
from src.teg_core_service.api.v1.schemas import (                                 # noqa: E402
    BulkTransferItem, BulkTransferRequest, TokenTransferRequest,
)

FRAME_REGISTRY = f"spiffe://{OWN}/service/eu-registry"
SENDER = "did:theprotocol:replay-sender"
OTHER = "did:theprotocol:replay-other"
RECEIVER = "did:theprotocol:replay-receiver"
FEECOLL = "teg:system:fee_collector"
FAR = "did:theprotocol:far"

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)
_ASYNC = sync_engine_url(_raw).replace("postgresql+psycopg2://", "postgresql://", 1).replace(
    "postgresql://", "postgresql+asyncpg://", 1)
_async_engine = create_async_engine(_ASYNC, poolclass=NullPool, connect_args={"statement_cache_size": 0})
db_session.AsyncSessionLocal = async_sessionmaker(_async_engine, expire_on_commit=False)


# ------------------------------------------------------------------------- a read that fails inside the database
HOLD_READ = ("FROM teg_funds_holds WHERE agent_id", "FROM teg_funds_holds WHERE agent_id",
             "FROM teg_funds_holds_unreadable WHERE agent_id")
SUSPENSION_READ = ("SELECT agent_teg_profiles.account_status", "FROM agent_teg_profiles",
                   "FROM agent_teg_profiles_unreadable")
FAIL = {"match": None, "find": None, "repl": None, "agent": None, "left": 0, "hits": 0}


def _rename_table(conn, cursor, statement, parameters, context, executemany):
    """While armed, the next matching statement (for `agent`, when named) reaches the server naming a table that does
    not exist: Postgres refuses it and the transaction is aborted."""
    f = FAIL
    if f["left"] > 0 and f["match"] in statement and (f["agent"] is None or f["agent"] in repr(parameters)):
        f["left"] -= 1
        f["hits"] += 1
        return statement.replace(f["find"], f["repl"], 1), parameters
    return statement, parameters


for _eng in (engine, db_session.engine, _async_engine.sync_engine):
    event.listen(_eng, "before_cursor_execute", _rename_table, retval=True)


def arm(read, agent=None):
    FAIL.update(match=read[0], find=read[1], repl=read[2], agent=agent, left=1, hits=0)


def disarm() -> int:
    hits = FAIL["hits"]
    FAIL.update(match=None, find=None, repl=None, agent=None, left=0, hits=0)
    return hits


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
CALLER = {"agent": SENDER}
APP = FastAPI()
APP.include_router(r.router)
APP.dependency_overrides[r.get_current_agent] = lambda: CALLER["agent"]
CLIENT = TestClient(APP, raise_server_exceptions=False)


# ------------------------------------------------------------------------------------------------ the fixtures
def seed():
    os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"
    disarm()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        treasury = SystemConfigCRUD.get_treasury_did(db)
        for aid, bal in ((SENDER, "100"), (OTHER, "100"), (RECEIVER, "0"), (FEECOLL, "0"), (treasury, "0")):
            db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(bal), audited_balance=Decimal(bal),
                                   locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=50,
                                   account_status="active"))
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


def unchanged(before):
    after = balances()
    assert after == before, {k: (before.get(k), after.get(k)) for k in after if before.get(k) != after.get(k)}


def conserved(before):
    assert sum(balances().values()) == sum(before.values()), (balances(), before)


def suspend(agent):
    db = SessionLocal()
    try:
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == agent).update({"account_status": "suspended"})
        db.query(SystemConfig).filter(SystemConfig.key == susp.record_key(agent)).delete()
        until = datetime.now(timezone.utc) + timedelta(days=1)
        db.add(SystemConfig(key=susp.record_key(agent), value=json.dumps(
            {"reason": "test suspension", "suspended_until": until.isoformat(), "duration_hours": 24})))
        db.commit()
    finally:
        db.close()


def reinstate(agent):
    db = SessionLocal()
    try:
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == agent).update({"account_status": "active"})
        db.query(SystemConfig).filter(SystemConfig.key == susp.record_key(agent)).delete()
        db.commit()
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


def refused(fn, status, *words, **kw):
    try:
        call(fn, **kw)
    except TEGException as e:
        txt = f"{e.detail} {getattr(e, 'detail_info', '')} {getattr(e, 'metadata', '')}"
        assert e.status_code == status and all(w in txt for w in words), (e.status_code, txt)
        return e
    except Exception as e:  # noqa: BLE001
        raise AssertionError(f"expected {status} {words}, got {type(e).__name__}: {str(e)[:200]}")
    raise AssertionError(f"expected {status} {words}: the call succeeded")


def place(agent):
    return call(fhr.place_hold, is_admin=True,
                req=fhr.PlaceHold(agent_id=agent, amount=None, source="admin", mode="enforce",
                                  act_id=f"place-{agent[-12:]}", expires_at=datetime.now(timezone.utc) + timedelta(days=7)))


def release(hold_id):
    return call(fhr.release_hold, hold_id=hold_id, is_admin=True,
                req=fhr.ReleaseHold(act_id="release-act-01", reason="released"))


def tx():
    return TokenTransferRequest(receiver_agent_id=RECEIVER, amount=Decimal("10"), fee_amount=Decimal("1"))


def transfer(sender, key):
    return call(tok.transfer_tokens, request=tx(), sender_id=sender, idempotency_key=key)


def key_status(sender, key):
    db = SessionLocal()
    try:
        row = db.query(IdempotencyRecord).filter(IdempotencyRecord.idempotency_key == f"xfer:{sender}:{key}").one_or_none()
        return None if row is None else row.status
    finally:
        db.close()


def unreadable_count(route):
    return REGISTRY.get_sample_value("teg_funds_hold_decisions_total", {"route": route, "decision": "unreadable"}) or 0.0


def cross_frame(transfer_id, source=SENDER):
    CALLER["agent"] = source
    now = datetime.now(timezone.utc)
    return CLIENT.post("/api/v1/cross-teg/transfer", json={
        "transfer_id": transfer_id, "correlation_id": f"corr-{transfer_id}", "source_teg_id": r.settings.teg_id,
        "source_registry_id": "registry-eu", "source_agent_id": source, "target_teg_id": "teg-asia",
        "target_registry_id": "registry-asia", "target_teg_url": "https://asia.test", "target_agent_id": FAR,
        "amount": "10", "authorization_token": "t", "expires_at": (now + timedelta(seconds=120)).isoformat(),
        "idempotency_key": transfer_id})


def source_row(transfer_id, source=SENDER, status=CrossTEGTransferStatus.COMPLETED):
    """This TEG's row of a cross-frame transfer it sent (role source), as the coordinator leaves it."""
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        db.add(CrossTEGTransfer(transfer_id=transfer_id, correlation_id=f"corr-{transfer_id}",
                                source_teg_id=r.settings.teg_id, source_registry_id="registry-eu", source_agent_id=source,
                                target_teg_id="teg-asia", target_registry_id="registry-asia", target_agent_id=FAR,
                                amount=Decimal("10"), status=status, role="source",
                                completed_at=now if status == CrossTEGTransferStatus.COMPLETED else None,
                                expires_at=now + timedelta(minutes=5)))
        db.commit()
    finally:
        db.close()


def shadow():
    os.environ["TEG_FUNDS_HOLD_MODE"] = "shadow"


# ------------------------------------------------------------------------------- a finished transfer's retry
def test_a_completed_transfer_answers_its_retry_after_the_sender_is_suspended():
    seed()
    before = balances()
    first = transfer(SENDER, "replay-susp-0001")
    done = balances()
    assert done[SENDER] == Decimal("89") and done[RECEIVER] == Decimal("10"), done
    suspend(SENDER)
    again = transfer(SENDER, "replay-susp-0001")
    assert again.transaction_id == first.transaction_id and again.amount == first.amount, (again, first)
    unchanged(done)
    refused(tok.transfer_tokens, 403, "suspended", request=tx(), sender_id=SENDER, idempotency_key="replay-susp-0002")
    unchanged(done)
    conserved(before)


def test_a_completed_transfer_answers_its_retry_after_the_sender_is_held():
    seed()
    before = balances()
    first = transfer(SENDER, "replay-held-0001")
    done = balances()
    place(SENDER)
    again = transfer(SENDER, "replay-held-0001")
    assert again.transaction_id == first.transaction_id, (again, first)
    unchanged(done)
    refused(tok.transfer_tokens, 423, fh.CODE, request=tx(), sender_id=SENDER, idempotency_key="replay-held-0002")
    unchanged(done)
    conserved(before)


def test_control_a_transfer_a_check_refused_leaves_its_key_free():
    seed()
    before = balances()
    suspend(SENDER)
    refused(tok.transfer_tokens, 403, "suspended", request=tx(), sender_id=SENDER, idempotency_key="replay-free-0001")
    reinstate(SENDER)
    h = place(SENDER)
    refused(tok.transfer_tokens, 423, fh.CODE, request=tx(), sender_id=SENDER, idempotency_key="replay-free-0002")
    release(h.hold_id)
    unchanged(before)
    for key in ("replay-free-0001", "replay-free-0002"):
        assert key_status(SENDER, key) != "pending", (key, key_status(SENDER, key))
    a = transfer(SENDER, "replay-free-0001")
    b = transfer(SENDER, "replay-free-0002")
    assert a.transaction_id != b.transaction_id
    after = balances()
    assert after[SENDER] == Decimal("78") and after[RECEIVER] == Decimal("20"), after
    conserved(before)


def test_control_a_check_whose_read_fails_inside_the_database_leaves_the_key_free():
    seed()
    before = balances()
    arm(SUSPENSION_READ, agent=SENDER)
    refused(tok.transfer_tokens, 503, susp.UNREADABLE_CODE, request=tx(), sender_id=SENDER,
            idempotency_key="replay-fault-001")
    assert disarm() == 1, "the suspension read never reached the database renamed"
    unchanged(before)
    assert key_status(SENDER, "replay-fault-001") != "pending", key_status(SENDER, "replay-fault-001")
    transfer(SENDER, "replay-fault-001")
    assert balances()[SENDER] == Decimal("89")
    conserved(before)


def test_a_completed_cross_frame_transfer_answers_its_retry_after_the_source_is_suspended_or_held():
    seed()
    source_row("xfer-replay-done-1")
    before = balances()
    suspend(SENDER)
    res = cross_frame("xfer-replay-done-1")
    assert res.status_code == 200, (res.status_code, res.text[:300])
    body = res.json()
    assert body["success"] is True and body["status"] == "completed" and body["transaction_hash"] == "xfer-replay-done-1", body
    res = cross_frame("xfer-replay-new-1")
    assert res.status_code == 403 and "agent_suspended" in res.text, (res.status_code, res.text[:200])
    reinstate(SENDER)
    place(SENDER)
    res = cross_frame("xfer-replay-done-1")
    assert res.status_code == 200 and res.json()["success"] is True, (res.status_code, res.text[:300])
    res = cross_frame("xfer-replay-new-2")
    assert res.status_code == 423 and fh.CODE in res.text, (res.status_code, res.text[:200])
    unchanged(before)


def test_control_another_sources_completed_transfer_is_not_answered_before_the_checks():
    seed()
    source_row("xfer-replay-other-1", source=OTHER)
    before = balances()
    suspend(SENDER)
    res = cross_frame("xfer-replay-other-1")
    assert res.status_code == 403 and "agent_suspended" in res.text, (res.status_code, res.text[:200])
    unchanged(before)


def test_control_a_cross_frame_transfer_that_did_not_complete_still_meets_the_checks():
    seed()
    for i, status in enumerate((CrossTEGTransferStatus.FAILED, CrossTEGTransferStatus.FUNDS_LOCKED,
                                CrossTEGTransferStatus.COMPENSATED)):
        source_row(f"xfer-replay-open-{i}", status=status)
    before = balances()
    suspend(SENDER)
    for i in range(3):
        res = cross_frame(f"xfer-replay-open-{i}")
        assert res.status_code == 403 and "agent_suspended" in res.text, (i, res.status_code, res.text[:200])
    unchanged(before)


# ------------------------------------------------------------------------------- a hold read that fails
def test_a_hold_read_that_fails_in_shadow_leaves_the_transfer_usable():
    seed()
    shadow()
    before, n = balances(), unreadable_count("/api/v1/token/transfer")
    arm(HOLD_READ)
    first = transfer(SENDER, "shadow-read-0001")
    assert disarm() == 1, "the hold read never reached the database renamed"
    assert unreadable_count("/api/v1/token/transfer") == n + 1
    after = balances()
    assert after[SENDER] == Decimal("89") and after[RECEIVER] == Decimal("10"), after
    again = transfer(SENDER, "shadow-read-0001")
    assert again.transaction_id == first.transaction_id
    unchanged(after)
    conserved(before)


def test_a_hold_read_that_fails_in_shadow_leaves_the_async_lock_usable():
    seed()
    shadow()
    n = unreadable_count("/api/v1/cross-teg/lock-async")
    arm(HOLD_READ)
    res = CLIENT.post("/api/v1/cross-teg/lock-async", headers={"Authorization": "Bearer x"},
                      json={"transfer_id": "xfer-shadow-lock-1", "sender_did": SENDER, "amount": "10",
                            "receiver_did": FAR})
    assert disarm() == 1, "the hold read never reached the database renamed"
    assert res.status_code == 200 and res.json()["status"] == "locked", (res.status_code, res.text[:300])
    assert unreadable_count("/api/v1/cross-teg/lock-async") == n + 1
    assert balances()[SENDER] == Decimal("90")


def test_a_hold_read_that_fails_in_shadow_leaves_the_batch_usable():
    seed()
    shadow()
    before, n = balances(), unreadable_count("/api/v1/token/transfer/bulk")
    arm(HOLD_READ)
    items = [BulkTransferItem(sender_agent_id=s, receiver_agent_id=RECEIVER, amount="10") for s in (SENDER, OTHER)]
    res = call(tok.bulk_transfer_tokens, request=BulkTransferRequest(transfers=items), is_admin=True)
    assert disarm() == 1, "the hold read never reached the database renamed"
    assert [x.status for x in res.results] == ["completed", "completed"], [(x.status, x.error) for x in res.results]
    assert unreadable_count("/api/v1/token/transfer/bulk") == n + 1
    after = balances()
    assert after[SENDER] == Decimal("90") and after[OTHER] == Decimal("90") and after[RECEIVER] == Decimal("20"), after
    conserved(before)


def test_a_hold_read_that_fails_in_shadow_leaves_the_drain_usable():
    treasury = seed()
    shadow()
    before, n = balances(), unreadable_count("/api/v1/admin/treasury/receive")
    arm(HOLD_READ)
    call(tr.treasury_receive, is_admin=True, idempotency_key="drain-shadow-0001",
         request=tr.TreasuryReceiveRequest(source_agent_id=SENDER, amount=Decimal("10"), reason="slash",
                                           reference_id="slash-shadow-1"))
    assert disarm() == 1, "the hold read never reached the database renamed"
    assert unreadable_count("/api/v1/admin/treasury/receive") == n + 1
    after = balances()
    assert after[SENDER] == Decimal("90") and after[treasury] == Decimal("10"), after
    conserved(before)


def test_a_batch_item_whose_suspension_read_fails_is_failed_alone():
    seed()
    before = balances()
    arm(SUSPENSION_READ, agent=SENDER)
    items = [BulkTransferItem(sender_agent_id=s, receiver_agent_id=RECEIVER, amount="10") for s in (SENDER, OTHER)]
    res = call(tok.bulk_transfer_tokens, request=BulkTransferRequest(transfers=items), is_admin=True)
    assert disarm() == 1, "the suspension read never reached the database renamed"
    by = {x.sender_agent_id: x for x in res.results}
    assert by[SENDER].status == "failed" and "could not read" in (by[SENDER].error or ""), by[SENDER]
    assert by[OTHER].status == "completed", by[OTHER]
    after = balances()
    assert after[SENDER] == Decimal("100") and after[OTHER] == Decimal("90") and after[RECEIVER] == Decimal("10"), after
    conserved(before)


def test_control_in_enforce_a_hold_read_that_fails_refuses_moves_nothing_and_leaves_the_key_free():
    seed()
    before, n = balances(), unreadable_count("/api/v1/token/transfer")
    arm(HOLD_READ)
    refused(tok.transfer_tokens, 503, fh.UNREADABLE_CODE, request=tx(), sender_id=SENDER,
            idempotency_key="enforce-read-0001")
    assert disarm() == 1, "the hold read never reached the database renamed"
    assert unreadable_count("/api/v1/token/transfer") == n + 1
    unchanged(before)
    transfer(SENDER, "enforce-read-0001")
    assert balances()[SENDER] == Decimal("89")
    conserved(before)


TESTS = [
    test_a_completed_transfer_answers_its_retry_after_the_sender_is_suspended,
    test_a_completed_transfer_answers_its_retry_after_the_sender_is_held,
    test_control_a_transfer_a_check_refused_leaves_its_key_free,
    test_control_a_check_whose_read_fails_inside_the_database_leaves_the_key_free,
    test_a_completed_cross_frame_transfer_answers_its_retry_after_the_source_is_suspended_or_held,
    test_control_another_sources_completed_transfer_is_not_answered_before_the_checks,
    test_control_a_cross_frame_transfer_that_did_not_complete_still_meets_the_checks,
    test_a_hold_read_that_fails_in_shadow_leaves_the_transfer_usable,
    test_a_hold_read_that_fails_in_shadow_leaves_the_async_lock_usable,
    test_a_hold_read_that_fails_in_shadow_leaves_the_batch_usable,
    test_a_hold_read_that_fails_in_shadow_leaves_the_drain_usable,
    test_a_batch_item_whose_suspension_read_fails_is_failed_alone,
    test_control_in_enforce_a_hold_read_that_fails_refuses_moves_nothing_and_leaves_the_key_free,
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
            disarm()
            os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
