"""V0677 77-S2 (B): a copied event is written `verified = False`, whatever it claims, until there is a signature to check.

`foreign_events.verified` was meant to say "the peer's store signed this event and the signature checked". Nothing
can check that today: the export (`GET /api/v1/events/export`, src/models/events.py `Event`) carries no signature, the
only signature this store makes is the Kafka record's HMAC under a key only the store holds (src/kafka_record_auth.py,
never stored with the event and never exported), and the fetch proves only the transport (TLS to the URL in the peer
row, this store's SVID presented). A weaker fact must not be written under that name, so the column stays False:

  1. both store paths write verified=False, also for an event that says "verified": true or carries a "signature";
  2. a tripwire: the export model has no signature field. The day one is added, this fails and says what to do next
     (verify it against the peer's published key and set verified only on success).

Control (run 2026-11-25, see the order's notes): with `"verified": bool(event.get("verified"))` written in the bulk
path, test 1 FAILS.
Run:  python tests/test_replication_never_verified.py   (or python -m pytest on it)
Needs no database: the session is a fake. DATABASE_URL only has to be set for the import (nothing connects).
"""
import asyncio
import importlib
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _import(name):
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module(name)


class _Res:
    def fetchall(self):
        return []

    def scalar_one_or_none(self):
        return None


def _capturing_session(params_seen):
    from sqlalchemy.dialects import postgresql

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, stmt):
            params_seen.append(stmt.compile(dialect=postgresql.dialect()).params)
            return _Res()

        async def commit(self):
            return None

        async def rollback(self):
            return None

    return _Session


def _claiming_events():
    return [
        {"id": str(uuid.uuid4()), "seq": 1, "event_type": "FxSwapSettled", "verified": True,
         "signature": "not-a-real-signature", "timestamp": "2026-11-25T10:00:00Z"},
        {"id": str(uuid.uuid4()), "seq": 2, "event_type": "LedgerBalanceChanged", "verified": "true",
         "timestamp": "2026-11-25T10:00:01Z"},
    ]


def test_the_bulk_store_never_marks_a_copy_verified():
    mod = _import("src.services.cross_frame_replicator")
    seen = []
    saved = mod.async_session_maker
    mod.async_session_maker = _capturing_session(seen)
    try:
        asyncio.run(mod._store_foreign_events_bulk("peer.invalid", _claiming_events()))
    finally:
        mod.async_session_maker = saved
    assert len(seen) == 1, seen
    flags = [seen[0].get(f"verified_m{i}", "absent") for i in range(2)]
    assert flags == [False, False], f"verified per row: {flags}"


def test_the_per_event_store_never_marks_a_copy_verified():
    mod = _import("src.services.cross_frame_replicator")
    seen = []
    saved = mod.async_session_maker
    mod.async_session_maker = _capturing_session(seen)
    try:
        asyncio.run(mod._store_foreign_event("peer.invalid", _claiming_events()[0]))
    finally:
        mod.async_session_maker = saved
    assert len(seen) == 1 and seen[0].get("verified", "absent") is False, seen


def test_the_export_still_carries_no_signature_to_check():
    events = _import("src.models.events")
    fields = set(events.Event.model_fields)
    signed = {f for f in fields if any(w in f.lower() for w in ("sig", "jws", "kid", "proof"))}
    assert not signed, (
        f"the export now carries {sorted(signed)}: verify it against the peer store's published key in the replicator "
        f"and set foreign_events.verified only when it checks (V0677 77-S2 left verified False for want of one)")


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # the runner prints every failure and exits non-zero
                failed += 1
                print("FAIL", name, "::", repr(e)[:300])
    sys.exit(1 if failed else 0)
