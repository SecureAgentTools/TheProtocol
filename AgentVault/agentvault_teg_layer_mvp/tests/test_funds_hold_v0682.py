"""V0682 82-FH: the funds hold on this TEG, on a real Postgres. While an account is held its units do not leave it.

Both layers are driven: the route checks (each route that takes a named agent's units elsewhere answers 423
agent_funds_held and moves nothing; money arriving lands and stays held; a stated-amount hold keeps its amount, the fee
counted; the drain into the treasury passes only through an escalation the registry recorded on the hold, counted
against its maximum; the correction of a refunded credit is never refused) and the database check (a debit no route
stopped is refused and counted, moves inside the account pass, a hold placed in shadow is only noted, off drops it). The
hold's own acts are idempotent, refuse what they must, and move no unit. Each scenario checks the balances it touched and
that the sum of all balances is unchanged.

Integration test (real Postgres, the real route code) against a THROWAWAY database (DATABASE_URL), never a production
schema. Handlers are called directly with a real session, the cross-TEG legs through FastAPI as this frame's registry,
as tests/test_suspension_fail_closed_v0682 does. Runner style (python tests/test_funds_hold_v0682.py) for the CI job's
"<passed>/<total> passed".

RED before 82-FH: there is no core/funds_hold, no hold route, no database check; a held account's units move on every
route.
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
from sqlalchemy import create_engine, text                                        # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine        # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402
from sqlalchemy.pool import NullPool                                              # noqa: E402

from src.teg_core_service.database.models import (                                # noqa: E402
    Base, AgentTEGProfile, SystemConfig, CrossTEGTransfer, CrossTEGTransferStatus,
)
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
from src.teg_core_service.core.error_handling import TEGException                  # noqa: E402
from src.teg_core_service.core import funds_hold as fh                            # noqa: E402
from src.teg_core_service.database.crud import SystemConfigCRUD                   # noqa: E402
import src.teg_core_service.database.db_session as db_session                     # noqa: E402
import src.teg_core_service.redis_client as rc                                    # noqa: E402
import src.teg_core_service.core.cross_teg.partner_cache as pc                    # noqa: E402
import src.teg_core_service.api.cross_teg_router as r                             # noqa: E402
import src.teg_core_service.api.v1.endpoints_token as tok                         # noqa: E402
import src.teg_core_service.api.v1.endpoints_treasury as tr                       # noqa: E402
import src.teg_core_service.api.v1.endpoints_exchange_admin as ex                 # noqa: E402
import src.teg_core_service.api.v1.endpoints_funds_hold as fhr                    # noqa: E402
import src.teg_core_service.api.v1.endpoints_admin_enhanced as adm                # noqa: E402
from src.teg_core_service.core.suspension import record_key, suspension_of         # noqa: E402
from src.teg_core_service.database.crud import AgentCRUD                          # noqa: E402
from src.teg_core_service.api.v1.schemas import (                                 # noqa: E402
    BulkTransferItem, BulkTransferRequest, TokenSystemTransferRequest, TokenTransferRequest,
)

FRAME_REGISTRY = f"spiffe://{OWN}/service/eu-registry"
HELD = "did:theprotocol:held-whole"            # a whole-account hold in enforce
PART = "did:theprotocol:held-part"             # a hold of a stated amount
SHAD = "did:theprotocol:held-shadow"           # a hold placed in shadow
OK = "did:theprotocol:not-held"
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
fh.install_backstop_alert(engine, _async_engine)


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
CALLER = {"agent": HELD}
APP = FastAPI()
APP.include_router(r.router)
APP.dependency_overrides[r.get_current_agent] = lambda: CALLER["agent"]
CLIENT = TestClient(APP, raise_server_exceptions=False)


def seed(backstop="enforce"):
    os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        treasury = SystemConfigCRUD.get_treasury_did(db)
        rows = ((HELD, "100"), (PART, "100"), (SHAD, "100"), (OK, "100"), (RECEIVER, "0"), (FEECOLL, "0"),
                (treasury, "0"), (ESCROW, "100"), (RESERVE, "100"))
        for aid, bal in rows:
            db.add(AgentTEGProfile(agent_id=aid, token_balance=Decimal(bal), audited_balance=Decimal(bal),
                                   locked_balance=Decimal("0"), wrapped_balance=Decimal("0"), reputation_score=50,
                                   account_status="active"))
        db.add(SystemConfig(key="teg_transfer_fee", value="1"))   # the fee a transfer without one pays
        db.commit()
    finally:
        db.close()
    assert fh.apply_backstop(engine, backstop) == f"installed ({backstop})"
    return treasury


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
    assert sum(balances().values()) == sum(before.values())


def call(fn, **kw):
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


def end(days=7):
    return datetime.now(timezone.utc) + timedelta(days=days)


def place(agent, amount=None, mode="enforce", act=None, source="admin", days=7):
    return call(fhr.place_hold, is_admin=True,
                req=fhr.PlaceHold(agent_id=agent, amount=None if amount is None else Decimal(amount), source=source,
                                  mode=mode, act_id=act or f"place-{agent[-10:]}-{amount}-{mode}", expires_at=end(days)))


def release(hold_id, act="release-act-01", reason="released"):
    return call(fhr.release_hold, hold_id=hold_id, is_admin=True, req=fhr.ReleaseHold(act_id=act, reason=reason))


SLASH = "slash-test-0001"   # V0683 83-FE: an escalation names the slash it lets take units; these drains all belong to it


def escalate(hold_id, esc, max_amount, slash=SLASH):
    return call(fhr.escalate_hold, hold_id=hold_id, is_admin=True,
                req=fhr.EscalateHold(escalation_id=esc, max_amount=Decimal(max_amount), slash_ref=slash))


def tx(amount, fee="1"):
    return dict(request=TokenTransferRequest(receiver_agent_id=RECEIVER, amount=Decimal(amount),
                                             fee_amount=None if fee is None else Decimal(fee)))


def transfer(sender, amount="10", fee="1", key=None):
    return call(tok.transfer_tokens, sender_id=sender, idempotency_key=key, **tx(amount, fee))


def receive(source, amount, esc=None, ref="slash-ref-1", slash=SLASH):
    return dict(is_admin=True, idempotency_key=None,
                request=tr.TreasuryReceiveRequest(source_agent_id=source, amount=Decimal(amount), reason="slash",
                                                  reference_id=ref, funds_hold_escalation_id=esc,
                                                  funds_hold_slash_ref=slash))


def used(esc):
    with engine.connect() as c:
        return c.execute(text("SELECT used_amount FROM teg_funds_hold_escalations WHERE escalation_id = :e"),
                         {"e": esc}).scalar()


def backstop_rows(agent):
    with engine.connect() as c:
        return c.execute(text("SELECT debit, decision, mark FROM teg_funds_hold_backstop WHERE agent_id = :a ORDER BY id"),
                         {"a": agent}).fetchall()


def refusals():
    return REGISTRY.get_sample_value("teg_funds_hold_backstop_refusals_total") or 0.0


def direct(agent, token_delta="0", locked_delta="0", mark=None):
    """One UPDATE of the balance row, as a route that forgot its check would write it (no route, no session code)."""
    with engine.begin() as c:
        if mark is not None:
            c.execute(text("SELECT set_config('teg.funds_hold_pass', :m, true)"), {"m": mark})
        c.execute(text("UPDATE agent_teg_profiles SET token_balance = token_balance + :t, "
                       "locked_balance = locked_balance + :l WHERE agent_id = :a"),
                  {"t": Decimal(token_delta), "l": Decimal(locked_delta), "a": agent})


def direct_refused(agent, token_delta, locked_delta="0", mark=None):
    try:
        direct(agent, token_delta, locked_delta, mark)
    except Exception as e:  # noqa: BLE001
        assert fh.is_backstop_refusal(e), f"refused for another reason: {type(e).__name__}: {str(e)[:200]}"
        return
    raise AssertionError(f"the database check let {token_delta} leave {agent}")


# ------------------------------------------------------------------------------------------------ the routes
def test_control_an_account_without_a_hold_moves():
    seed()
    before = balances()
    transfer(OK, "10", "1")
    after = balances()
    assert after[OK] == Decimal("89") and after[RECEIVER] == Decimal("10") and after[FEECOLL] == Decimal("1"), after
    conserved(before)


def test_a_whole_account_hold_refuses_every_route_that_takes_its_units():
    seed()
    h = place(HELD)
    assert h.active and h.whole_account and h.mode == "enforce", h
    before = balances()
    for fn, kw in ((tok.transfer_tokens, dict(sender_id=HELD, idempotency_key=None, **tx("10"))),
                   (tok.transfer_to_system, dict(sender_id=HELD, request=TokenSystemTransferRequest(
                       system_account_type="treasury", amount=Decimal("10")))),
                   (ex.exchange_move, dict(is_admin=True, request=ex.ExchangeMoveRequest(
                       from_did=HELD, to_did="@exchange_escrow", amount=Decimal("10"), reason="order",
                       idempotency_key="exch-held-0001"))),
                   (tr.fx_move, dict(is_admin=True, request=tr.FxMoveRequest(
                       from_did=HELD, to_did="@fx_reserve", amount=Decimal("10"), reason="swap",
                       idempotency_key="fx-held-000001"))),
                   (tr.treasury_receive, receive(HELD, "10"))):
        refused(fn, 423, fh.CODE, h.hold_id, **kw)
    res = CLIENT.post("/api/v1/cross-teg/lock-async", headers={"Authorization": "Bearer x"},
                      json={"transfer_id": "xfer-held-lock-1", "sender_did": HELD, "amount": "10",
                            "receiver_did": "did:theprotocol:far"})
    assert res.status_code == 423 and fh.CODE in res.text, (res.status_code, res.text[:200])
    CALLER["agent"] = HELD
    now = datetime.now(timezone.utc)
    res = CLIENT.post("/api/v1/cross-teg/transfer", json={
        "transfer_id": "xfer-held-start", "correlation_id": "c", "source_teg_id": r.settings.teg_id,
        "source_registry_id": "registry-eu", "source_agent_id": HELD, "target_teg_id": "teg-asia",
        "target_registry_id": "registry-asia", "target_teg_url": "https://asia.test", "target_agent_id": "did:x:far",
        "amount": "10", "authorization_token": "t", "expires_at": (now + timedelta(seconds=120)).isoformat(),
        "idempotency_key": "xfer-held-start"})
    assert res.status_code == 423 and fh.CODE in res.text, (res.status_code, res.text[:200])
    unchanged(before)
    items = [BulkTransferItem(sender_agent_id=s, receiver_agent_id=RECEIVER, amount="10") for s in (HELD, OK)]
    res = call(tok.bulk_transfer_tokens, request=BulkTransferRequest(transfers=items), is_admin=True)
    by = {x.sender_agent_id: x for x in res.results}
    assert by[HELD].status == "failed" and fh.CODE in (by[HELD].error or ""), by[HELD]
    assert by[OK].status == "completed", by[OK]
    after = balances()
    assert after[HELD] == Decimal("100") and after[OK] == Decimal("90"), after
    conserved(before)


def test_money_arrives_and_stays_held():
    seed()
    place(HELD)
    call(tok.transfer_tokens, sender_id=OK, idempotency_key=None,
         request=TokenTransferRequest(receiver_agent_id=HELD, amount=Decimal("10"), fee_amount=Decimal("1")))
    assert balances()[HELD] == Decimal("110")
    refused(tok.transfer_tokens, 423, fh.CODE, sender_id=HELD, idempotency_key=None, **tx("1"))
    assert balances()[HELD] == Decimal("110")


def test_a_stated_amount_hold_keeps_its_amount_and_counts_the_fee():
    seed()
    h = place(PART, "60")
    before = balances()
    transfer(PART, "30", "1")                                            # leaves 69
    # the route's own refusal names the hold (the database check would also refuse, without the name)
    refused(tok.transfer_tokens, 423, fh.CODE, h.hold_id, sender_id=PART, idempotency_key=None, **tx("8.5", "1"))  # 59.5
    refused(tok.transfer_tokens, 423, fh.CODE, h.hold_id, sender_id=PART, idempotency_key=None, **tx("8.5", None))  # set fee
    transfer(PART, "8", None)                                            # leaves exactly 60
    assert balances()[PART] == Decimal("60")
    conserved(before)


def test_a_batch_counts_the_senders_earlier_items():
    seed()
    place(PART, "60")
    items = [BulkTransferItem(sender_agent_id=PART, receiver_agent_id=RECEIVER, amount="20") for _ in range(3)]
    res = call(tok.bulk_transfer_tokens, request=BulkTransferRequest(transfers=items), is_admin=True)
    assert [x.status for x in res.results] == ["completed", "completed", "failed"], res.results
    assert fh.CODE in (res.results[2].error or "")
    assert balances()[PART] == Decimal("60")


def test_a_hold_placed_in_shadow_never_refuses_and_the_ledger_notes_it():
    seed()
    h = place(SHAD, mode="shadow")
    assert h.mode == "shadow"
    transfer(SHAD, "10", "1")
    assert balances()[SHAD] == Decimal("89")
    assert [(Decimal(d), dec) for d, dec, _m in backstop_rows(SHAD)] == [(Decimal("11"), "would_refuse")]


def test_release_ends_the_hold_and_answers_its_replay():
    seed()
    h = place(HELD)
    refused(tok.transfer_tokens, 423, fh.CODE, sender_id=HELD, idempotency_key=None, **tx("10"))
    out = release(h.hold_id, "release-held-01")
    assert not out.active and out.release_reason == "released"
    transfer(HELD, "10", "1")
    assert balances()[HELD] == Decimal("89")
    assert release(h.hold_id, "release-held-01").replay
    refused(fhr.release_hold, 409, "funds_hold_released", hold_id=h.hold_id, is_admin=True,
            req=fhr.ReleaseHold(act_id="release-other-1", reason="resolved"))


def test_the_drain_passes_only_through_an_escalation_recorded_on_the_hold():
    treasury = seed()
    h = place(HELD)
    before = balances()
    refused(tr.treasury_receive, 423, fh.CODE, "only through an escalation", **receive(HELD, "20"))
    refused(tr.treasury_receive, 423, fh.CODE, "not recorded", **receive(HELD, "20", "esc-unknown-001"))
    assert escalate(h.hold_id, "esc-slash-0001", "30").used_amount == Decimal("0")
    call(tr.treasury_receive, **receive(HELD, "20", "esc-slash-0001", "slash-ref-1"))
    assert used("esc-slash-0001") == Decimal("20")
    refused(tr.treasury_receive, 423, fh.CODE, "allows 10", **receive(HELD, "15", "esc-slash-0001", "slash-ref-2"))
    call(tr.treasury_receive, **receive(HELD, "10", "esc-slash-0001", "slash-ref-3"))
    assert used("esc-slash-0001") == Decimal("30")
    after = balances()
    assert after[HELD] == Decimal("70") and after[treasury] == Decimal("30"), after
    h2 = place(PART, "60")
    escalate(h2.hold_id, "esc-part-00001", "50")
    refused(tr.treasury_receive, 423, fh.CODE, "another account", **receive(HELD, "5", "esc-part-00001", "slash-ref-4"))
    release(h.hold_id)
    refused(fhr.escalate_hold, 409, "funds_hold_released", hold_id=h.hold_id, is_admin=True,
            req=fhr.EscalateHold(escalation_id="esc-late-00001", max_amount=Decimal("5"), slash_ref=SLASH))
    call(tr.treasury_receive, **receive(HELD, "5", None, "slash-ref-5"))   # no longer held
    assert balances()[HELD] == Decimal("65")
    conserved(before)


def test_the_routes_through_the_transfer_service_a_booted_teg_uses():
    """patch_transfer_service (event_store_integration runs it at boot) puts EnhancedTransferService behind every module's
    TransferService. The drain passes its escalation mark through that service too: an argument the base takes and the
    override does not is a TypeError at the route (the drain would answer 500 on a running TEG, never on a bare one)."""
    import src.teg_core_service.transfer_service_enhanced as tse
    from src.teg_core_service.database import crud
    original, emit = crud.TransferService, tse._emit_transfer_event
    tse._emit_transfer_event = _noop_async            # the event store is not part of this test
    tse.patch_transfer_service()
    try:
        assert tr.TransferService is tse.EnhancedTransferService and tok.TransferService is tse.EnhancedTransferService
        treasury = seed()
        h = place(HELD)
        before = balances()
        refused(tr.treasury_receive, 423, fh.CODE, "only through an escalation", **receive(HELD, "20"))
        escalate(h.hold_id, "esc-boot-00001", "25")
        call(tr.treasury_receive, **receive(HELD, "20", "esc-boot-00001", "slash-ref-b1"))
        assert used("esc-boot-00001") == Decimal("20")
        refused(tok.transfer_tokens, 423, fh.CODE, h.hold_id, sender_id=HELD, idempotency_key=None, **tx("10"))
        transfer(OK, "10", "1")
        after = balances()
        assert after[HELD] == Decimal("80") and after[treasury] == Decimal("20") and after[OK] == Decimal("89"), after
        conserved(before)
    finally:
        for m in list(sys.modules.values()):
            if getattr(m, "TransferService", None) is tse.EnhancedTransferService:
                setattr(m, "TransferService", original)
        tse._emit_transfer_event = emit


def test_a_correction_is_never_refused():
    seed()
    place(HELD)
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        db.add(CrossTEGTransfer(transfer_id="xfer-rev-held", correlation_id="xfer-rev-held", source_teg_id="teg-asia",
                                source_registry_id="unknown", source_agent_id="did:x:far", target_teg_id=r.settings.teg_id,
                                target_registry_id="unknown", target_agent_id=HELD, amount=Decimal("10"),
                                status=CrossTEGTransferStatus.COMPLETED, role="target", completed_at=now,
                                expires_at=now + timedelta(minutes=5)))
        db.query(AgentTEGProfile).filter(AgentTEGProfile.agent_id == FEECOLL).update(
            {"token_balance": Decimal("0.05"), "audited_balance": Decimal("0.05")})
        db.commit()
    finally:
        db.close()
    before = balances()
    res = CLIENT.post("/api/v1/cross-teg/reverse-async", headers={"Authorization": "Bearer x"},
                      json={"transfer_id": "xfer-rev-held", "receiver_did": HELD, "amount": "10"})
    assert res.status_code == 200 and res.json()["status"] == "reversed", (res.status_code, res.text[:200])
    assert balances()[HELD] == before[HELD] - Decimal("9.95")
    assert backstop_rows(HELD) == []


def test_the_database_check_refuses_what_a_route_let_through_and_the_key_stays_usable():
    seed()
    h = place(HELD)
    before, count = balances(), refusals()
    os.environ["TEG_FUNDS_HOLD_MODE"] = "shadow"     # the route only counts: as if it had forgotten its check
    try:
        e = refused(tok.transfer_tokens, 423, fh.CODE, "the ledger refused", sender_id=HELD,
                    idempotency_key="idem-held-0001", **tx("10"))
        assert (e.metadata or {}).get("backstop") is True, e.metadata
        assert refusals() == count + 1, (refusals(), count)
        unchanged(before)
        with engine.connect() as c:   # the refused transfer's row says so (it stayed PENDING before)
            rows = c.execute(text("SELECT status FROM teg_transactions WHERE sender_agent_id = :a"), {"a": HELD}).fetchall()
        assert [str(x[0]).upper() for x in rows] == ["FAILED"], rows
        res = CLIENT.post("/api/v1/cross-teg/lock-async", headers={"Authorization": "Bearer x"},
                          json={"transfer_id": "xfer-held-lock-2", "sender_did": HELD, "amount": "10",
                                "receiver_did": "did:theprotocol:far"})
        assert res.status_code == 423 and fh.CODE in res.text, (res.status_code, res.text[:200])
        unchanged(before)
    finally:
        os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"
    release(h.hold_id)
    transfer(HELD, "10", "1", key="idem-held-0001")    # the refused attempt left the key free
    assert balances()[HELD] == Decimal("89")
    conserved(before)


def test_the_database_check_on_its_own():
    seed()
    place(HELD)
    place(PART, "60")
    count = refusals()
    direct_refused(HELD, "-10")
    assert refusals() == count + 1
    direct_refused(HELD, "-10", mark="esc:not-a-real-one")
    direct(HELD, "5")                                   # a credit
    direct(HELD, "-10", "10")                           # into its own lock
    direct(HELD, "10", "-10")                           # out of its lock
    direct(HELD, "0", "10")                             # a reservation (the sync lock adds to the lock only)
    direct(HELD, "-10", "-10")                          # its finish, made before the hold
    direct(HELD, "-5", mark="correction")               # the correction of a refunded credit
    direct(PART, "-40")                                 # leaves 60
    direct_refused(PART, "-1")                          # would leave 59
    after = balances()
    assert after[HELD] == Decimal("90") and after[PART] == Decimal("60"), after


def test_the_database_check_counts_an_escalation_within_its_maximum():
    seed()
    h = place(HELD)
    h2 = place(PART, "60")
    escalate(h.hold_id, "esc-direct-001", "30")
    escalate(h2.hold_id, "esc-direct-002", "50")
    direct(HELD, "-20", mark="esc:esc-direct-001")
    assert used("esc-direct-001") == Decimal("20")
    direct_refused(HELD, "-15", mark="esc:esc-direct-001")
    assert used("esc-direct-001") == Decimal("20")      # the refused update counted nothing
    direct_refused(HELD, "-5", mark="esc:esc-direct-002")   # another account's escalation
    direct(HELD, "-10", mark="esc:esc-direct-001")
    assert used("esc-direct-001") == Decimal("30") and balances()[HELD] == Decimal("70")


def test_shadow_notes_and_off_drops_the_database_check():
    seed()
    place(HELD)
    assert fh.apply_backstop(engine, "shadow") == "rewritten (shadow)"
    direct(HELD, "-10")
    assert [(Decimal(d), dec) for d, dec, _m in backstop_rows(HELD)] == [(Decimal("10"), "would_refuse")]
    assert fh.apply_backstop(engine, "off") == "dropped"
    assert fh.apply_backstop(engine, "off") == "absent"
    direct(HELD, "-10")
    assert len(backstop_rows(HELD)) == 1 and balances()[HELD] == Decimal("80")
    assert fh.apply_backstop(engine, "enforce") == "installed (enforce)"
    assert fh.apply_backstop(engine, "enforce") == "rewritten (enforce)"
    direct_refused(HELD, "-10")


def test_the_hold_acts_answer_their_replays_refuse_what_they_must_and_move_nothing():
    treasury = seed()
    before = balances()
    h = place(HELD, act="act-place-0001")
    again = place(HELD, act="act-place-0001")
    assert again.replay and again.hold_id == h.hold_id
    refused(fhr.place_hold, 409, "funds_hold_act_reused", is_admin=True,
            req=fhr.PlaceHold(agent_id=HELD, amount=Decimal("5"), source="admin", mode="enforce",
                              act_id="act-place-0001", expires_at=end()))
    for i, system in enumerate((treasury, FEECOLL, ESCROW, RESERVE)):
        refused(fhr.place_hold, 400, "funds_hold_system_account", is_admin=True,
                req=fhr.PlaceHold(agent_id=system, source="admin", mode="enforce", act_id=f"act-system-{i:04d}",
                                  expires_at=end()))
    for days, act in ((-1, "act-past-00001"), (fh.MAX_HOLD_DAYS + 1, "act-long-00001")):
        refused(fhr.place_hold, 400, "funds_hold_end", is_admin=True,
                req=fhr.PlaceHold(agent_id=OK, source="admin", mode="enforce", act_id=act, expires_at=end(days)))
    later = end(10)
    out = call(fhr.renew_hold, hold_id=h.hold_id, is_admin=True, req=fhr.RenewHold(act_id="act-renew-0001", expires_at=later))
    assert out.renewed_at is not None
    assert call(fhr.renew_hold, hold_id=h.hold_id, is_admin=True,
                req=fhr.RenewHold(act_id="act-renew-0001", expires_at=later)).replay
    refused(fhr.renew_hold, 409, "funds_hold_end", hold_id=h.hold_id, is_admin=True,
            req=fhr.RenewHold(act_id="act-renew-0002", expires_at=end(9)))
    escalate(h.hold_id, "esc-acts-00001", "40")
    assert escalate(h.hold_id, "esc-acts-00001", "40").replay
    refused(fhr.escalate_hold, 409, "funds_hold_escalation_reused", hold_id=h.hold_id, is_admin=True,
            req=fhr.EscalateHold(escalation_id="esc-acts-00001", max_amount=Decimal("41"), slash_ref=SLASH))
    place(PART, "60")
    place(SHAD, mode="shadow")
    listed = call(fhr.list_holds, is_admin=True, agent_id=None, limit=100)
    assert {x.agent_id for x in listed} == {HELD, PART, SHAD}
    release(h.hold_id, "act-release-01", "resolved")
    assert {x.agent_id for x in call(fhr.list_holds, is_admin=True, agent_id=None, limit=100)} == {PART, SHAD}
    status = call(fhr.hold_status, is_admin=True)
    assert status["mode"] == "enforce" and status["backstop_installed"] and status["active_holds"] == 2, status
    unchanged(before)


def test_off_refuses_new_holds_and_reads_nothing_but_still_releases():
    seed()
    h = place(HELD)
    escalate(h.hold_id, "esc-off-000001", "5")
    os.environ["TEG_FUNDS_HOLD_MODE"] = "off"
    try:
        assert fh.apply_backstop(engine) == "dropped"
        refused(fhr.place_hold, 409, fh.OFF_CODE, is_admin=True,
                req=fhr.PlaceHold(agent_id=OK, source="admin", mode="enforce", act_id="act-off-place1",
                                  expires_at=end()))
        refused(fhr.renew_hold, 409, fh.OFF_CODE, hold_id=h.hold_id, is_admin=True,
                req=fhr.RenewHold(act_id="act-off-renew1", expires_at=end(10)))
        refused(fhr.escalate_hold, 409, fh.OFF_CODE, hold_id=h.hold_id, is_admin=True,
                req=fhr.EscalateHold(escalation_id="esc-off-000002", max_amount=Decimal("5"), slash_ref=SLASH))
        assert escalate(h.hold_id, "esc-off-000001", "5").replay      # a recorded act still answers
        transfer(HELD, "10", "1")                                       # off: the hold changes nothing
        assert balances()[HELD] == Decimal("89")
        assert not release(h.hold_id, "act-off-release").active
    finally:
        os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"


def test_a_hold_keeps_the_lower_of_the_two_modes():
    seed()
    assert place(PART, "10", mode="shadow").mode == "shadow"
    assert place(OK, "10", mode="enforce").mode == "enforce"
    os.environ["TEG_FUNDS_HOLD_MODE"] = "shadow"
    try:
        out = place(HELD, mode="enforce")
        assert out.mode == "shadow" and out.teg_mode == "shadow", out
    finally:
        os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"
    transfer(HELD, "10", "1")                    # placed in shadow: never refuses, even once this TEG enforces
    assert balances()[HELD] == Decimal("89")


def test_no_reinstate_lever_touches_a_hold():
    """Nothing that reinstates touches a hold. The TEG's levers (the admin reinstate route and the crud under it, a
    suspension that ends inside its read, the cross-TEG unblock) each clear a suspension or a block of a held account and
    leave its hold as it was: the hold's row unchanged, and its units still refused."""
    import json
    seed()
    h = place(HELD)
    before = balances()

    def row():
        with engine.connect() as c:
            return tuple(c.execute(text("SELECT released_at, release_reason, expires_at, amount, mode FROM teg_funds_holds "
                                        "WHERE hold_id = :h"), {"h": h.hold_id}).one())
    row0 = row()
    assert row0[0] is None and row0[4] == "enforce", row0

    def suspend(hours=1):
        db = SessionLocal()
        try:
            AgentCRUD.suspend_agent(db, HELD, hours, "a test suspension")
        finally:
            db.close()

    def still_held(lever):
        assert row() == row0, f"{lever} touched the hold"
        refused(tok.transfer_tokens, 423, fh.CODE, h.hold_id, sender_id=HELD, idempotency_key=None, **tx("10"))
        unchanged(before)

    suspend()
    refused(tok.transfer_tokens, 403, sender_id=HELD, idempotency_key=None, **tx("10"))   # suspended: refused first
    out = call(adm.reinstate_agent, agent_id=HELD, is_admin=True)
    assert out["status"] == "active", out
    still_held("the admin reinstate")
    suspend()
    db = SessionLocal()
    try:
        ended = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        db.execute(text("UPDATE system_config SET value = :v WHERE key = :k"),
                   {"v": json.dumps({"reason": "a test suspension", "suspended_until": ended}), "k": record_key(HELD)})
        db.commit()
        assert suspension_of(db, HELD) is None, "the ended suspension is no longer one"
    finally:
        db.close()
    still_held("a suspension that ended")
    assert asyncio.run(r.block_external_agent(HELD, admin_auth=True, body={"reason": "test"}))["status"] == "blocked"
    assert asyncio.run(r.unblock_external_agent(HELD, admin_auth=True, body={"reason": "test"}))["status"] == "unblocked"
    still_held("the cross-TEG unblock")


TESTS = [
    test_control_an_account_without_a_hold_moves,
    test_a_whole_account_hold_refuses_every_route_that_takes_its_units,
    test_money_arrives_and_stays_held,
    test_a_stated_amount_hold_keeps_its_amount_and_counts_the_fee,
    test_a_batch_counts_the_senders_earlier_items,
    test_a_hold_placed_in_shadow_never_refuses_and_the_ledger_notes_it,
    test_release_ends_the_hold_and_answers_its_replay,
    test_the_drain_passes_only_through_an_escalation_recorded_on_the_hold,
    test_the_routes_through_the_transfer_service_a_booted_teg_uses,
    test_a_correction_is_never_refused,
    test_the_database_check_refuses_what_a_route_let_through_and_the_key_stays_usable,
    test_the_database_check_on_its_own,
    test_the_database_check_counts_an_escalation_within_its_maximum,
    test_shadow_notes_and_off_drops_the_database_check,
    test_the_hold_acts_answer_their_replays_refuse_what_they_must_and_move_nothing,
    test_off_refuses_new_holds_and_reads_nothing_but_still_releases,
    test_a_hold_keeps_the_lower_of_the_two_modes,
    test_no_reinstate_lever_touches_a_hold,
]


def _alarm(signum, frame):
    raise TimeoutError("scenario exceeded 60 s (a hang is the failure)")


def _cleanup():
    """Leave the database as the other suites expect it: no check on the balance rows."""
    try:
        fh.apply_backstop(engine, "off")
        with engine.begin() as c:
            c.exec_driver_sql(f"DROP FUNCTION IF EXISTS {fh.FUNCTION}()")
    except Exception as e:  # noqa: BLE001
        print(f"cleanup: {type(e).__name__}: {str(e)[:160]}")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    try:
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
                os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"
    finally:
        _cleanup()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
