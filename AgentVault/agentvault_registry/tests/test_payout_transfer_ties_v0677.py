"""V0677 77-S1 (the seam, part 1): a Guild order or a contract milestone paid to a worker on another registry records
the transfer that paid it.

Such a payout has no rail of its own: the escrow stages the worker's share through the poster (or the client, or the
organization's agent), whose own POST /api/v1/teg/cross-registry-transfer moves it on a stable Idempotency-Key. The
transfer's answer names the transfer (a 2PC or saga transfer id, an FX swap id, an FX route id), and nothing kept it:
the order's `settled` event names the payout, the fee and the payee, and the transfer's own events say
"cross_registry:" with no order, so the tie order <-> transfer lived only in the idempotency cache for 24 hours. Now
guild_work_orders.payout_transfer_id and contract_milestones.payout_transfer_id (migration 0268) take it where the answer
is read: the Guild's verify and dispute payout (routers/guild.py), the organization's held-payout replay
(routers/org_commission.py) and a milestone's release (services/contract_settlement.drive_release), through
services/payout_ties. The first id written stays (a replay under the same key answers the same id).

The columns on a real Postgres (built by the migrations) are in tests/test_seam_ties_v0677_db.py.
RED before the change: services/payout_ties does not exist and no site writes the column.
"""
from __future__ import annotations

import asyncio
import contextlib
import types
from decimal import Decimal

import pytest

from tests.test_org_commission import OID, _Resp, _split_payout, _stage_verify, split, stage  # noqa: F401  (fixtures)

XFER = "5d0c7a2e-9b1f-4e3a-8c6d-2f4b1a0e9c7d"


@pytest.fixture(autouse=True)
def _no_funds_holds(monkeypatch):
    # V0683 83-FF: a payout asks the funds holds in every mode; the stand-in session holds no hold table, and no hold
    # binds anyone here (the holds' own tests: test_funds_hold_*_db.py)
    from tests._doubles import no_funds_holds
    no_funds_holds(monkeypatch)


def _ties():
    from agentvault_registry.services import payout_ties
    return payout_ties


class _R:
    def __init__(self, body, status_code=200):
        self._b, self.status_code = body, status_code

    def json(self):
        if isinstance(self._b, Exception):
            raise self._b
        return self._b


def test_the_transfer_is_read_from_the_answer():
    t = _ties()
    assert t.transfer_id_of(_R({"transfer_id": XFER, "status": "completed"})) == XFER
    assert t.transfer_id_of(_R({"route_id": "rt-1", "status": "completed"})) == "rt-1"     # an answer naming its route
    assert t.transfer_id_of(_R({"status": "completed"})) is None
    assert t.transfer_id_of(_R(ValueError("not json"))) is None
    assert t.transfer_id_of(_R(["a list"])) is None
    assert t.transfer_id_of(None) is None
    assert t.transfer_id_of(_R({"transfer_id": "x" * 400})) == "x" * 160, "the column's width"


class _Db:
    def __init__(self):
        self.calls = []

    async def execute(self, stmt, params=None):
        self.calls.append((" ".join(str(stmt).split()), dict(params or {})))
        return types.SimpleNamespace(rowcount=1, scalar=lambda: 1)

    async def commit(self):
        pass

    def begin_nested(self):
        self.savepoints = getattr(self, "savepoints", 0) + 1   # the tie is written inside a savepoint
        return contextlib.nullcontext()


def test_the_order_and_the_milestone_keep_the_first_transfer_written():
    t = _ties()
    db = _Db()
    assert asyncio.run(t.record_order_payout(db, "gwo_1", _R({"transfer_id": XFER}))) == XFER
    assert asyncio.run(t.record_milestone_payout(db, "ctr_1", 2, _R({"transfer_id": XFER}))) == XFER
    (o_sql, o_p), (m_sql, m_p) = db.calls
    assert o_sql == ("UPDATE guild_work_orders SET payout_transfer_id = :t WHERE id = :o AND payout_transfer_id IS NULL")
    assert o_p == {"t": XFER, "o": "gwo_1"}
    assert m_sql == ("UPDATE contract_milestones SET payout_transfer_id = :t WHERE contract_id = :c AND seq = :s "
                     "AND payout_transfer_id IS NULL")
    assert m_p == {"t": XFER, "c": "ctr_1", "s": 2}


def test_an_answer_that_names_no_transfer_writes_nothing():
    t = _ties()
    db = _Db()
    assert asyncio.run(t.record_order_payout(db, "gwo_1", _R({"status": "completed"}))) is None
    assert asyncio.run(t.record_milestone_payout(db, "ctr_1", 1, None)) is None
    assert db.calls == []


def test_each_tie_is_written_inside_a_savepoint():
    t = _ties()
    db = _Db()
    asyncio.run(t.record_order_payout(db, "gwo_1", _R({"transfer_id": XFER})))
    asyncio.run(t.record_milestone_payout(db, "ctr_1", 2, _R({"transfer_id": XFER})))
    assert db.savepoints == 2 and len(db.calls) == 2


def test_a_tie_write_that_fails_is_logged_and_never_raised(caplog):
    """The money has moved when the tie is written: a failing write must not fail the settle it rides in."""
    t = _ties()

    class _Broken(_Db):
        async def execute(self, stmt, params=None):
            raise RuntimeError("column payout_transfer_id does not exist")

    with caplog.at_level("WARNING"):
        assert asyncio.run(t.record_order_payout(_Broken(), "gwo_1", _R({"transfer_id": XFER}))) is None
        assert asyncio.run(t.record_milestone_payout(_Broken(), "ctr_1", 2, _R({"transfer_id": XFER}))) is None
    said = [r.getMessage() for r in caplog.records if "payout-tie" in r.getMessage()]
    assert len(said) == 2 and "gwo_1" in said[0] and "ctr_1/2" in said[1], said


def test_a_session_without_savepoints_cannot_fail_the_payout_either(caplog):
    """A session object that offers no savepoint (an unexpected caller) costs the tie, never the payout."""
    t = _ties()

    class _NoSavepoint:
        async def execute(self, stmt, params=None):   # pragma: no cover - must not be reached
            raise AssertionError("no write outside a savepoint")

    with caplog.at_level("WARNING"):
        assert asyncio.run(t.record_order_payout(_NoSavepoint(), "gwo_1", _R({"transfer_id": XFER}))) is None
    assert any("payout-tie" in r.getMessage() for r in caplog.records)


# ── the Guild's two remote payouts, through the real _verify and _dispute_payout ────────────────────────────────────

async def test_a_remote_settle_records_the_transfer_that_paid_the_worker(stage):
    stage.answer = _Resp(200, {"status": "completed", "transfer_id": XFER})
    res = await _stage_verify(stage)
    assert res["status"] == "settled"
    (sql, params), = [(s, p) for s, p in stage.db.calls if "payout_transfer_id" in s]
    assert params == {"t": XFER, "o": OID}, params
    settled = [i for i, (s, _p) in enumerate(stage.db.calls) if "SET status='settled'" in s]
    tied = [i for i, (s, _p) in enumerate(stage.db.calls) if "payout_transfer_id" in s]
    assert tied and settled and tied[0] < settled[0], "the tie is written in the settle's own transaction, before its flip"


async def test_a_refused_remote_settle_records_no_transfer(stage):
    stage.answer = _Resp(403, text='{"detail": "Agent spend policy violation (no funds moved)"}')
    with pytest.raises(Exception):
        await _stage_verify(stage)
    assert not [s for s, _p in stage.db.calls if "payout_transfer_id" in s]


async def test_a_rulings_remote_share_records_its_transfer(split):
    split.answer = _Resp(200, {"status": "completed", "transfer_id": XFER})
    await _split_payout(split)
    (params,) = [p for s, p in split.db.calls if "payout_transfer_id" in s]
    assert params == {"t": XFER, "o": OID}, params


# ── a contract milestone released to a provider on another registry ─────────────────────────────────────────────────

def test_a_remote_milestone_release_records_the_transfer(monkeypatch):
    from agentvault_registry.services import contract_settlement as cs
    from agentvault_registry.services import escrow
    db = _Db()

    async def _legs(db_, c, m):
        return Decimal("0"), [("did:theprotocol:asia:provider", Decimal("10"), "m1:settle")]

    async def _nothing(*a, **k):
        return None

    async def _seq(db_, cid):
        return 1

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, content=None):
            if json is None and content is not None:   # V0680 79-RB: a settlement sends its exact bytes (content=), with its marker
                import json as _j; json = _j.loads(content)
            return types.SimpleNamespace(status_code=200, text="", json=lambda: {"status": "completed", "transfer_id": XFER})
    import httpx
    from agentvault_registry.services import deal_thread_events as dte
    monkeypatch.setattr(cs, "compute_release_legs", _legs)
    monkeypatch.setattr(escrow, "escrow_payout", _nothing)
    monkeypatch.setattr(escrow, "escrow_deposit", _nothing)
    monkeypatch.setattr(cs, "audit", _nothing)
    monkeypatch.setattr(cs, "next_seq", _seq)
    monkeypatch.setattr(cs, "emit", lambda *a, **k: None)
    monkeypatch.setattr(cs, "announce_release", lambda *a, **k: None)
    monkeypatch.setattr(dte, "post_settled", _nothing)
    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    c = {"id": "ctr_1", "origin_surface": "direct", "counterparty_home_registry": "asia", "client_did": "did:theprotocol:eu:client",
         "provider_did": "did:theprotocol:asia:provider", "payee_did": None, "total_amount": Decimal("10"), "currency": "ECU"}
    asyncio.run(cs.drive_release(db, c, {"seq": 1, "amount": Decimal("10")}, actor_did="did:theprotocol:eu:client",
                                 auth_header="Bearer the-clients-own", claim=2))
    tied = [p for s, p in db.calls if "UPDATE contract_milestones SET payout_transfer_id" in s]
    assert tied == [{"t": XFER, "c": "ctr_1", "s": 1}], db.calls
    released = [i for i, (s, _p) in enumerate(db.calls) if "SET status='released'" in s]
    first_tie = next(i for i, (s, _p) in enumerate(db.calls) if "payout_transfer_id" in s)
    assert released and first_tie < released[0], "recorded with the release, before its flip"
