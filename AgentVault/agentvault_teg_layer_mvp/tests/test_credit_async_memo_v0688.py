"""V0688 F8: the async lane keeps the sender's message on the receiving row (api/cross_teg_router.py: /credit-async and /credit-async-bulk).

A passport buy funded over the async cross-frame lane arrives here as a credit the registry's reactor asks for after it catches the
Initiated event. The event carries the sender's message (the deposit reference `agdep:<order id>`); the credit used to write the receiving
row without it, so a read of what arrived under a reference (endpoints_forensics: references) never counted a top-up that came this way.
The credit now writes the message it was handed on the row: the single call, the bulk call on the sync path and on the async path. The two
bulk paths also name the credit leg on the row, as the single call does: a row that names none credits 0 in the read by reference.

Integration test (real Postgres, the route functions called as the reactor calls them) against a THROWAWAY database (DATABASE_URL), never a
production schema. Runner style (python tests/test_credit_async_memo_v0688.py) for the CI job's "<passed>/<total> passed".
"""
import asyncio
import os
import signal
import sys
import types
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine                                              # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402

from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
from src.teg_core_service.database.models import Base, CrossTEGTransfer           # noqa: E402
import src.teg_core_service.api.cross_teg_router as r                             # noqa: E402
import src.teg_core_service.api.v1.endpoints_forensics as fr                      # noqa: E402

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)

LOOP = asyncio.new_event_loop()
SENDER, RECEIVER = "did:theprotocol:home.frame:buyer", "did:theprotocol:venue.frame:gateway"
REF = "agdep:order-memo-1"
ROUTE = "fxroute:r1:egress agdep:order-memo-2"


def run(coro):
    return LOOP.run_until_complete(coro)


async def _no_partner_rule(caller, route):
    return None


def _wire():
    r._require_local_caller = lambda request, authorization, route: "local"
    r._require_current_partner = _no_partner_rule
    r.transfer_protocol = types.SimpleNamespace(_get_session=lambda: SessionLocal())     # the sync bulk path's session, as the service builds it


def _memo_of(tid):
    db = SessionLocal()
    try:
        row = db.query(CrossTEGTransfer).filter(CrossTEGTransfer.transfer_id == tid, CrossTEGTransfer.role == "target").one()
        return row.memo
    finally:
        db.close()


def _arrived(ref, senders=(SENDER,)):
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        req = fr.ArrivedRequest(receiver=RECEIVER, since=now - timedelta(hours=1), until=now + timedelta(hours=1),
                                references=[fr.Reference(ref=ref, senders=list(senders))])
        out = fr.forensic_arrived(req, True, db)
        return {x["ref"]: (x["count"], Decimal(x["credited_total"])) for x in out["references"]}[ref]
    finally:
        db.close()


def _payload(tid, amount="100", memo=None):
    p = {"transfer_id": tid, "sender_did": SENDER, "receiver_did": RECEIVER, "source_frame": "home.frame", "amount": amount}
    if memo is not None:
        p["memo"] = memo
    return p


def test_the_memo_a_payload_carries_is_what_the_row_keeps_and_nothing_else():
    assert r._target_memo({"memo": REF}) == REF
    assert r._target_memo({"memo": ROUTE}) == ROUTE
    assert len(r._target_memo({"memo": "m" * 900})) == 500
    for none in ({}, {"memo": ""}, {"memo": None}, {"memo": 7}, {"memo": ["x"]}, None, "agdep:x"):
        assert r._target_memo(none) is None, none
    assert CrossTEGTransfer.__table__.c.memo.type.length >= 500


def test_the_single_credit_keeps_the_message_and_a_read_by_reference_counts_it():
    out = run(r.credit_async(_payload("memo-single", memo=REF), None, None))
    assert out["status"] == "credited" and out["credited_amount"] == "99.500000", out
    assert _memo_of("memo-single") == REF
    assert _arrived(REF) == (1, Decimal("99.5")), _arrived(REF)
    run(r.credit_async(_payload("memo-none"), None, None))
    assert _memo_of("memo-none") is None
    assert _arrived(REF) == (1, Decimal("99.5")), "a credit with no message names no reference"


def _bulk(tag, async_db):
    r._TEG_BULK_USE_ASYNC_DB = async_db
    out = run(r.credit_async_bulk({"transfers": [_payload(f"{tag}-a", "200", ROUTE), _payload(f"{tag}-b", "50", REF), _payload(f"{tag}-c")]},
                                  None, None))
    assert [x["status"] for x in out["results"]] == ["credited"] * 3, out
    assert (_memo_of(f"{tag}-a"), _memo_of(f"{tag}-b"), _memo_of(f"{tag}-c")) == (ROUTE, REF, None)


def test_the_bulk_credit_keeps_the_message_on_the_sync_path():
    before = _arrived(REF)
    _bulk("bulk-sync", False)
    assert _arrived(REF) == (before[0] + 1, before[1] + Decimal("49.75")), _arrived(REF)
    assert _arrived("agdep:order-memo-2") == (1, Decimal("199.0")), _arrived("agdep:order-memo-2")


def test_the_bulk_credit_keeps_the_message_on_the_async_path():
    before = _arrived(REF)
    _bulk("bulk-async", True)
    assert _arrived(REF) == (before[0] + 1, before[1] + Decimal("49.75")), _arrived(REF)
    assert _arrived("agdep:order-memo-2") == (2, Decimal("398.0")), _arrived("agdep:order-memo-2")


def test_a_second_delivery_of_the_same_transfer_changes_nothing():
    before = _arrived(REF)
    out = run(r.credit_async(_payload("memo-single", memo=REF), None, None))
    assert out["status"] == "already_credited" and _arrived(REF) == before


TESTS = [
    test_the_memo_a_payload_carries_is_what_the_row_keeps_and_nothing_else,
    test_the_single_credit_keeps_the_message_and_a_read_by_reference_counts_it,
    test_the_bulk_credit_keeps_the_message_on_the_sync_path,
    test_the_bulk_credit_keeps_the_message_on_the_async_path,
    test_a_second_delivery_of_the_same_transfer_changes_nothing,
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
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        _wire()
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
