"""V0679 78-HS: a held swap dead letter (phase swap_unknown) is closed by an admin act on the ledger's own evidence, on a REAL Postgres.

services/fx_held_close.py reads each of the swap's legs by its key (routers/teg_integration.swap_leg_keys) on the TEG that ran it and, for
the legs on this frame, in the event store beside it; the TEG and the store are fakes here, at the module's two reads (read_teg_leg,
read_store_leg), so each case states exactly what each source answers.

  - nothing moved: the row closes, nothing owed, its evidence (two reads, the keys, who and why) on the row and an audit row written;
  - only the lock moved: the row is handed to the keeper, whose pass refunds the sender on the swap's OWN refund leg (from @fx_reserve,
    under the swap's refund key) and marks the row refunded;
  - the credit moved: refused (409), the credit named, the row untouched;
  - a leg that lands between the two reads refuses (the race); a write another writer beat refuses; a source that disagrees with the
    TEG refuses by name; a source that cannot be read refuses (503) and says what; a second call is refused by name;
  - a row parked before the stage was a column is placed from its note's fixed wording (the sandbox's six read "the source lock's
    outcome is not known"), and one this act cannot place is refused.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import inspect
import uuid
from decimal import Decimal
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from tests._doubles import keeper_sessions  # noqa: E402

SENDER, RECEIVER = "did:theprotocol:home.test:fx-sender", "did:theprotocol:dest.test:fx-receiver"
ADMIN = "developer:1"
SANDBOX_NOTE = ("the source lock's outcome is not known (TypeError: TransferService.execute_transfer() got an unexpected keyword argument "
                "'entry_ref'); swap {sid}: lock key=..., refund key=..., 4 SBXA from did:theprotocol:sbx into the local fx_reserve; memo ")


@pytest.fixture
async def mk(monkeypatch):
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    keeper_sessions(monkeypatch, maker)
    yield maker
    await engine.dispose()


async def _row(mk, *, stage="lock", note=None, phase="swap_unknown", dest="teg-dest", status="pending"):
    from agentvault_registry import models
    sid = str(uuid.uuid4())
    rid = str(uuid.uuid4())
    async with mk() as s:
        s.add(models.FxRouteDeadLetter(id=rid, route_id=sid, origin_did=SENDER, amount=Decimal("4"), currency="SBXA",
                                       parked_at_did="@fx_reserve", phase=phase, status=status, retries=0, receiver_did=RECEIVER,
                                       last_error=(note or "").replace("{sid}", sid) or None, swap_stage=stage,
                                       dest_teg_id=dest if stage else None, created_at=dt.datetime.now(dt.timezone.utc)))
        await s.commit()
    return rid, sid


def _keys(sid):
    from agentvault_registry.routers.teg_integration import swap_leg_keys
    return swap_leg_keys(sid)


@pytest.fixture
def ledger(monkeypatch):
    """The fake TEG and store: `teg[key]` and `store[key]` name each answer (a list: one per read, the last repeating)."""
    from agentvault_registry.routers import teg_integration
    from agentvault_registry.services import fx_held_close as fhc
    state = {"teg": {}, "store": {}, "teg_reads": [], "store_reads": []}

    def _next(table, key, default):
        v = state[table].get(key, default)
        if isinstance(v, list):
            return v.pop(0) if len(v) > 1 else v[0]
        return v

    async def teg_read(base, key):
        state["teg_reads"].append((base, key))
        ans = _next("teg", key, "not_run")
        return {"answer": ans, "executions": []} if ans != "unreadable" else {"answer": ans, "why": "the TEG answered 502"}

    async def store_read(key, around):
        state["store_reads"].append(key)
        ans = _next("store", key, "none")
        return {"answer": ans, "events": []} if ans != "unreadable" else {"answer": ans, "why": "the event store answered 503"}

    async def dest_base(teg_id, reg_id):
        return f"https://{teg_id}.nginx-teg:8443"

    async def audit(db, **kw):   # security_audit_logs is a migration's table: the act's audit call is what is recorded here
        state["audits"].append((kw["action"], kw["target_id"], kw["outcome"], kw.get("details")))
    from agentvault_registry.services import admin_audit
    state["audits"] = []
    monkeypatch.setattr(admin_audit, "log_admin_action", audit)
    monkeypatch.setattr(fhc, "read_teg_leg", teg_read)
    monkeypatch.setattr(fhc, "read_store_leg", store_read)
    monkeypatch.setattr(teg_integration, "_resolve_dest_teg_mtls_base", dest_base)
    return state


async def _close(mk, rid, reason="the six held swaps of teg0677's TypeError"):
    from agentvault_registry.services import fx_held_close as fhc
    async with mk() as s:
        return await fhc.close_held(s, rid, actor=ADMIN, reason=reason)


async def _refused(mk, rid, **kw):
    from agentvault_registry.services import fx_held_close as fhc
    with pytest.raises(fhc.CloseRefused) as e:
        await _close(mk, rid, **kw)
    return e.value


async def _get(mk, rid):
    async with mk() as s:
        return (await s.execute(text("SELECT phase, status, closed_by, closed_reason, close_evidence, resolved_at FROM fx_route_dead_letters "
                                     "WHERE id = :i"), {"i": rid})).mappings().one()


async def test_nothing_moved_closes_the_row_nothing_owed_with_its_evidence_and_an_audit_row(mk, ledger):
    rid, sid = await _row(mk)
    out = await _close(mk, rid)
    assert out["outcome"] == "nothing_owed", out
    r = await _get(mk, rid)
    assert (r["phase"], r["status"], r["closed_by"]) == ("swap_unknown", "closed", ADMIN) and r["resolved_at"] is not None
    ev = r["close_evidence"]
    k = _keys(sid)
    assert len(ev["reads"]) == 2 and ev["read_by"] == ADMIN and ev["reason"].startswith("the six held swaps")
    assert {leg: ev["reads"][0]["legs"][leg]["key"] for leg in ("lock", "credit", "refund")} == {x: k[x] for x in ("lock", "credit", "refund")}
    assert ev["reads"][0]["legs"]["credit"]["store"]["answer"] == "not_read", "the destination's store is not read from here, and says so"
    assert [(a, t, o) for a, t, o, _d in ledger["audits"]] == [("fx.dead_letter.close_held", rid, "success")]
    assert ledger["audits"][0][3] == {"outcome": "nothing_owed", "swap_id": sid, "stage": "lock", "reason": ev["reason"]}
    assert {b for b, _k in ledger["teg_reads"]} == {"http://teg-layer:8080", "https://teg-dest.nginx-teg:8443"}


async def test_only_the_lock_moved_hands_it_to_the_keeper_which_refunds_on_the_swaps_own_refund_leg(mk, ledger, monkeypatch):
    rid, sid = await _row(mk)
    k = _keys(sid)
    ledger["teg"][k["lock"]], ledger["store"][k["lock"]] = "moved", "recorded"
    assert (await _close(mk, rid))["outcome"] == "refundable"
    assert (await _get(mk, rid))["phase"] == "swap_refundable"
    from agentvault_registry.background_tasks import fx_router_keeper as K
    from agentvault_registry.routers import teg_integration
    moved = []

    class _Resp:
        def json(self):
            return {"transaction_id": "tx-refund-1"}

    async def move(base, key, **m):
        moved.append(m)
        return "moved", _Resp(), ""
    monkeypatch.setattr(teg_integration, "_fx_move_until_known", move)
    async with mk() as s:
        out = await K.FxRouterKeeper()._refund_held_swaps(s, 8)
    assert out["refunded"] == 1 and moved == [{"from_did": "@fx_reserve", "to_did": SENDER, "amount": Decimal("4"),
                                               "reason": "fx_swap_refund", "idem_key": k["refund"]}], moved
    r = await _get(mk, rid)
    assert (r["phase"], r["status"]) == ("swap_refundable", "refunded")


async def test_the_lock_and_its_refund_moved_close_it_nothing_owed(mk, ledger):
    rid, sid = await _row(mk, stage="refund")
    k = _keys(sid)
    for leg in ("lock", "refund"):
        ledger["teg"][k[leg]], ledger["store"][k[leg]] = "moved", "recorded"
    assert (await _close(mk, rid))["outcome"] == "nothing_owed"


@pytest.mark.parametrize("stage", ["credit", "refund"])
async def test_the_credit_moved_closes_the_row_as_delivered(mk, ledger, stage):
    """91-SI: the exchange was made. This letter keeps no terms, so no record is written, and the evidence says so."""
    rid, sid = await _row(mk, stage=stage)
    k = _keys(sid)
    ledger["teg"][k["lock"]], ledger["store"][k["lock"]] = "moved", "recorded"
    ledger["teg"][k["credit"]] = "moved"
    assert (await _close(mk, rid))["outcome"] == "made"
    r = await _get(mk, rid)
    assert (r["phase"], r["status"]) == ("swap_unknown", "delivered")
    assert r["close_evidence"]["outcome"] == "made" and r["close_evidence"]["record"].startswith("none")
    e = await _refused(mk, rid)
    assert (e.status, e.code) == (409, "already_closed") and "delivered" in e.sentence, e.sentence


@pytest.mark.parametrize("lock,refund", [("not_run", "not_run"), ("moved", "moved")], ids=["no lock", "a refund too"])
async def test_a_credit_the_other_legs_contradict_closes_nothing(mk, ledger, lock, refund):
    rid, sid = await _row(mk, stage="credit")
    k = _keys(sid)
    for leg, answer in (("lock", lock), ("refund", refund)):
        ledger["teg"][k[leg]], ledger["store"][k[leg]] = answer, "recorded" if answer == "moved" else "none"
    ledger["teg"][k["credit"]] = "moved"
    e = await _refused(mk, rid)
    assert (e.status, e.code) == (409, "disagree") and "the credit moved" in e.sentence, e.sentence
    r = await _get(mk, rid)
    assert (r["phase"], r["status"], r["close_evidence"]) == ("swap_unknown", "pending", None)


async def test_a_leg_that_lands_between_the_two_reads_refuses_the_close(mk, ledger):
    rid, sid = await _row(mk)
    k = _keys(sid)
    ledger["teg"][k["lock"]] = ["not_run", "moved"]
    ledger["store"][k["lock"]] = ["none", "recorded"]
    e = await _refused(mk, rid)
    assert (e.status, e.code) == (409, "changed") and "the lock changed between the two reads" in e.sentence, e.sentence
    assert (await _get(mk, rid))["status"] == "pending"


async def test_a_write_another_writer_beat_refuses_and_writes_nothing(mk, ledger, monkeypatch):
    from agentvault_registry.services import fx_held_close as fhc
    rid, _sid = await _row(mk)
    real, calls = fhc.read_legs, []

    async def claimed_in_between(row, placed):
        calls.append(1)
        if len(calls) == 2:      # right before the write, a keeper (or another close) takes the row
            async with mk() as s:
                await s.execute(text("UPDATE fx_route_dead_letters SET claimed_by = 'another' WHERE id = :i"), {"i": rid})
                await s.commit()
        return await real(row, placed)
    monkeypatch.setattr(fhc, "read_legs", claimed_in_between)
    e = await _refused(mk, rid)
    assert (e.status, e.code) == (409, "raced"), e.sentence
    r = await _get(mk, rid)
    assert (r["status"], r["close_evidence"]) == ("pending", None)


@pytest.mark.parametrize("teg,store,want", [("moved", "none", "its TEG moved it and the store holds no record of it"),
                                            ("not_run", "recorded", "its TEG holds no move and the store records one")])
async def test_a_store_that_disagrees_with_the_teg_refuses_by_name(mk, ledger, teg, store, want):
    rid, sid = await _row(mk)
    k = _keys(sid)
    ledger["teg"][k["lock"]], ledger["store"][k["lock"]] = teg, store
    e = await _refused(mk, rid)
    assert (e.status, e.code) == (409, "disagree") and want in e.sentence and "the lock's sources disagree" in e.sentence, e.sentence


async def test_a_source_that_cannot_be_read_refuses_and_says_what(mk, ledger):
    rid, sid = await _row(mk, stage="credit")
    k = _keys(sid)
    ledger["teg"][k["lock"]], ledger["store"][k["lock"]] = "moved", "recorded"
    ledger["teg"][k["credit"]] = "unreadable"
    e = await _refused(mk, rid)
    assert (e.status, e.code) == (503, "unknown") and "the credit could not be read on its TEG (the TEG answered 502)" in e.sentence
    rid2, sid2 = await _row(mk)
    ledger["store"][_keys(sid2)["refund"]] = "unreadable"
    e2 = await _refused(mk, rid2)
    assert e2.status == 503 and "the refund could not be read in the event store" in e2.sentence, e2.sentence



@pytest.mark.parametrize("leg", ["lock", "refund"])
async def test_a_leg_in_flight_with_no_store_record_refuses_the_close_and_writes_nothing(mk, ledger, leg):
    """session-tester's review probe (M8, 78-HS): a leg the TEG holds PENDING, with no record in the store yet, is no evidence that it
    never moves. Read as not run, a pending lock that completes later would close "nothing owed" and nobody would refund it; so the close
    refuses (503, naming the leg in flight) and the row stays held, nothing written and no audit of a close."""
    rid, sid = await _row(mk)
    ledger["teg"][_keys(sid)[leg]] = "in_flight"
    assert ledger["store"].get(_keys(sid)[leg]) in (None, "none"), "the store holds no record of the leg"
    e = await _refused(mk, rid)
    assert (e.status, e.code) == (503, "unknown") and f"the {leg} is in flight on its TEG" in e.sentence, e.sentence
    r = await _get(mk, rid)
    assert (r["phase"], r["status"], r["close_evidence"], r["closed_by"]) == ("swap_unknown", "pending", None, None)
    assert not [a for a in ledger["audits"] if a[2] == "success"], "no close was audited"

async def test_a_second_call_is_refused_by_name(mk, ledger):
    rid, _sid = await _row(mk)
    await _close(mk, rid)
    e = await _refused(mk, rid)
    assert (e.status, e.code) == (409, "already_closed") and f"by {ADMIN}" in e.sentence, e.sentence


async def test_an_old_row_is_placed_from_its_notes_wording_and_one_it_cannot_place_is_refused(mk, ledger):
    from agentvault_registry.services import fx_held_close as fhc
    rid, _sid = await _row(mk, stage=None, note=SANDBOX_NOTE)
    out = await _close(mk, rid)
    assert out["outcome"] == "nothing_owed" and out["evidence"]["placed_by"] == "note" and out["evidence"]["stage"] == "lock"
    assert out["evidence"]["reads"][0]["legs"]["credit"]["teg"]["answer"] == "not_attempted", "a lock-stage swap never sent its credit"
    rid2, _ = await _row(mk, stage=None, note="something the swap never wrote")
    e = await _refused(mk, rid2)
    assert (e.status, e.code) == (409, "not_placed")
    assert fhc.place(type("R", (), {"swap_stage": None, "last_error": "the credit's outcome is not known (504); swap s: credit "
                                    "key=k on teg-x (5 B to d), refund key=r"})()) == \
        {"stage": "credit", "dest_teg_id": "teg-x", "dest_registry_id": None, "placed_by": "note"}


@pytest.mark.parametrize("phase,status,code", [("pre_conversion", "pending", "not_a_held_swap"), ("swap_unknown", "refunded", "not_pending")])
async def test_a_row_that_is_no_pending_held_swap_is_refused(mk, ledger, phase, status, code):
    rid, _sid = await _row(mk, phase=phase, status=status)
    assert (await _refused(mk, rid)).code == code


async def test_a_reason_is_required_and_the_route_asks_the_treasury_admin_flag(mk, ledger):
    rid, _sid = await _row(mk)
    assert (await _refused(mk, rid, reason="x")).code == "reason"
    from agentvault_registry.routers import teg_integration as T
    src = inspect.getsource(T.fx_dead_letter_close_held)
    assert 'require_admin_flag("admin_treasury")' in src and "close_held(db, dl_id" in src
