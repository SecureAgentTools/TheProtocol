"""V0689 89-NE: an A2A payment whose settling transfer has no known answer is not "failed".

The token stays settling and its payer is told nothing wrong; the stale-settlement sweep asks this registry's ledger what became of the
move, by the transfer id in the kept answer: arrived settles the token, ended without a debit fails it, everything else waits.
"""
from __future__ import annotations

import types
from decimal import Decimal

import httpx
import pytest

from agentvault_registry.background_tasks import a2a_payment_expiry as sweep
from agentvault_registry.routers import a2a_payment as a2a
from agentvault_registry.routers import teg_integration as ti
from tests.test_a2a_settle_reads_the_status import PAYEE, PAYER, _Resp, _Sess, _background, _run, _wire
from tests.test_a2a_settle_sweep_asks_first import _Db as _SweepDb
from tests.test_a2a_settle_sweep_asks_first import _kept, _own, _row, _store, _token, conn  # noqa: F401  (conn: the sweep over SQLite)

XF = "0f0e0d0c-0000-4000-8000-000000000001"
XREG = "teg.cross-registry-transfer"
UNKNOWN = f"Cross-registry transfer service unavailable (outcome not known): the answer was lost (transfer_id={XF}). Do not send it again."
ENDS = "2020-01-01T00:00:00+00:00"


def _settle():
    return _run(a2a._settle_via_transfer("jwt", PAYEE, Decimal("2"), None, "m"))


# ── the settlement call itself ───────────────────────────────────────────────

@pytest.mark.parametrize("smart_send", [False, True])
@pytest.mark.parametrize("local", [False, True])
def test_an_answer_that_says_the_outcome_is_not_known_is_not_a_failure(monkeypatch, local, smart_send):
    _wire(monkeypatch, _Resp(503, {"detail": UNKNOWN}), local=local, smart_send=smart_send)
    with pytest.raises(a2a.SettlementNotKnown) as said:
        _settle()
    assert said.value.transfer_id == XF


@pytest.mark.parametrize("status,detail", [
    (409, "This Idempotency-Key is claimed on this endpoint by a request that is still running."),
    (503, "This request was not sent, because its key could not be kept. Press again in a minute, it counts once (not sent)."),
    (503, "Cross-registry transfer service unavailable"),
    (504, "Gateway Time-out"),
])
def test_a_refusal_that_leaves_an_earlier_send_open_is_not_a_failure(monkeypatch, status, detail):
    _wire(monkeypatch, _Resp(status, {"detail": detail}))
    with pytest.raises(a2a.SettlementNotKnown):
        _settle()


@pytest.mark.parametrize("smart_send", [False, True])
def test_a_lost_answer_is_not_a_failure(monkeypatch, smart_send):
    client = _wire(monkeypatch, None, smart_send=smart_send)

    async def _lost(*a, **k):
        raise httpx.ReadTimeout("slow")
    client.post = _lost
    with pytest.raises(a2a.SettlementNotKnown):
        _settle()


@pytest.mark.parametrize("smart_send", [False, True])
def test_a_call_that_was_never_made_is_a_failure(monkeypatch, smart_send):
    client = _wire(monkeypatch, None, smart_send=smart_send)

    async def _never(*a, **k):
        raise httpx.ConnectError("refused")
    client.post = _never
    assert _settle() is None


@pytest.mark.parametrize("status,detail", [
    (503, "Cross-registry transfer service unavailable (no funds moved)"),
    (403, "lacks required permission: a2a.pay (no funds moved)"),
    (400, "Insufficient balance"),
])
def test_a_refusal_that_moved_nothing_is_a_failure(monkeypatch, status, detail):
    _wire(monkeypatch, _Resp(status, {"detail": detail}))
    assert _settle() is None


# ── the background settle ────────────────────────────────────────────────────

def test_the_token_of_an_unknown_outcome_stays_settling_and_names_the_move(monkeypatch):
    auth, sent = _background(monkeypatch, _Resp(503, {"detail": UNKNOWN}))
    assert (auth.status, auth.settlement_tx_id) == ("settling", XF) and sent == []


def test_a_background_task_that_breaks_around_the_call_leaves_the_token_settling(monkeypatch):
    auth = types.SimpleNamespace(id="tok-0001", caller_did=PAYER, target_agent_did=PAYEE, amount=Decimal("2"), status="settling",
                                 settlement_tx_id=None, settled_at=None, task_id=None)

    async def _breaks(*a, **k):
        raise RuntimeError("something went wrong after the transfer was asked for")
    monkeypatch.setattr(a2a, "_settle_via_transfer", _breaks)
    monkeypatch.setattr(a2a, "AsyncSessionLocal", lambda: _Sess(auth))
    _run(a2a._process_settlement_async(auth_id="tok-0001", caller_jwt="j", receiver_did=PAYEE, amount=Decimal("2"), message="m",
                                       contract_id=None))
    assert auth.status == "settling"


# ── the sweep asks the ledger ────────────────────────────────────────────────

def _held(conn, monkeypatch, *, repeat=True, detail=UNKNOWN, record=True):
    """A stale token whose transfer kept an answer "not known" under the settlement's key."""
    _token(conn, "tok-1")
    error = {"status_code": 503, "detail": detail}
    if repeat:
        error["repeat"] = {"transfer_id": XF, "expires_at": ENDS, "until": 1.0, "payer": PAYER, "target_teg_id": "teg-b",
                           "target_registry_id": "reg-b", "source_frame": "a.example", "target_frame": "b.example"}
    _store(monkeypatch, _kept(XREG, "tok-1", {"body_hash": _own("tok-1", XREG), "error": error}) if record else {})


def _ledger_says(monkeypatch, outcome):
    asked = []

    async def _record(transfer_id, expires_at):
        asked.append((transfer_id, expires_at))
        return outcome
    monkeypatch.setattr(ti, "ledger_record_outcome", _record)
    return asked


def _follow(monkeypatch, *, fails=False):
    """What a send that arrived owes beyond the units (the events, the notice, the balances), recorded."""
    done, plain = [], _SweepDb.execute

    async def _execute(self, stmt, *a, **k):     # the payer's row: the sweep's stand-in database holds no agents
        if "FROM agents" in str(stmt):
            return types.SimpleNamespace(scalar_one=lambda: types.SimpleNamespace(id=7, did=PAYER))
        return await plain(self, stmt, *a, **k)
    monkeypatch.setattr(_SweepDb, "execute", _execute)

    async def _success(client, headers, agent, sender_did, receiver_did, amount, message, send, xfer_tx_id, db):
        done.append((sender_did, receiver_did, amount, send["transfer_id"], xfer_tx_id))
        if fails:
            raise RuntimeError("the event store is away")

    async def _token_for(*a, **k):
        return "t"
    monkeypatch.setattr(ti, "record_two_phase_success", _success)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token_for)
    return done


@pytest.mark.parametrize("fails", [False, True])
def test_the_sweep_settles_a_token_whose_send_the_ledger_says_arrived(conn, monkeypatch, fails):
    _held(conn, monkeypatch)
    asked = _ledger_says(monkeypatch, "arrived")
    done = _follow(monkeypatch, fails=fails)
    _run(sweep._expire_stale_tokens())
    assert asked == [(XF, ENDS)] and _row(conn, "tok-1") == ("settled", XF)
    assert done == [(PAYER, PAYEE, "2.000000", XF, XF)]      # what its own answer would have brought runs once
    _run(sweep._expire_stale_tokens())
    assert len(done) == 1 and len(asked) == 1


def test_the_sweep_fails_a_token_whose_send_ended_without_a_debit(conn, monkeypatch):
    _held(conn, monkeypatch)
    _ledger_says(monkeypatch, "nothing_moved")
    _run(sweep._expire_stale_tokens())
    assert _row(conn, "tok-1") == ("failed", None)


def test_the_sweep_waits_while_the_ledger_does_not_know_and_keeps_the_move(conn, monkeypatch):
    _held(conn, monkeypatch)
    _ledger_says(monkeypatch, "not_known")
    _run(sweep._expire_stale_tokens())
    assert _row(conn, "tok-1") == ("settling", XF)


def test_a_move_noted_on_the_token_is_still_asked_about_when_the_kept_answer_is_gone(conn, monkeypatch):
    _held(conn, monkeypatch, record=False)
    conn.execute(a2a.A2APaymentAuthorization.__table__.update().values(settlement_tx_id=XF))
    conn.commit()
    asked = _ledger_says(monkeypatch, "arrived")
    _run(sweep._expire_stale_tokens())
    assert [a[0] for a in asked] == [XF] and asked[0][1] and _row(conn, "tok-1") == ("settled", XF)


def test_without_a_move_to_ask_about_the_sweep_waits(conn, monkeypatch):
    _held(conn, monkeypatch, repeat=False, detail="The transfer is running (outcome not known).")
    asked = _ledger_says(monkeypatch, "nothing_moved")
    _run(sweep._expire_stale_tokens())
    assert asked == [] and _row(conn, "tok-1") == ("settling", None)


def test_control_a_kept_refusal_that_moved_nothing_fails_the_token_without_asking(conn, monkeypatch):
    _held(conn, monkeypatch, repeat=False, detail="Insufficient balance (no funds moved)")
    asked = _ledger_says(monkeypatch, "arrived")
    _run(sweep._expire_stale_tokens())
    assert asked == [] and _row(conn, "tok-1") == ("failed", None)
