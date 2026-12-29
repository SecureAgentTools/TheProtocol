"""V0683 83-FE: a held sender's cross-registry transfer answers 423 and says that nothing moved, on both rails.

The TEG answers 423 only when the paying account's funds are held, before anything moved (core/funds_hold: its route
check, or its ledger check, which rolls the debit back). The cross-registry route read that 423 as an outage: the
two-phase rail fell to its last branch ("Cross-registry transfer service unavailable", 503) and the async rail to "TEG
lock-async failure" (503). A payment that waits for the hold then failed instead of waiting: the A2A settle to a payee
on another registry reads only a 423 as "put the token back" (routers/a2a_payment._settle_via_transfer), and the 503
was kept under the Idempotency-Key, so the same key answered it again after the hold ended.

Drives the real rails (_cross_registry_transfer_run with backend 2pc, and _cross_registry_transfer_async) with the TEG
answered by a script. Doubles: the database session, the receiver's home, the peer checks, the TEG token. RED on
4fc4669c5: the two-phase and the async rail answer 503.
"""
from __future__ import annotations

import asyncio
import json
import types

import httpx
import pytest
from fastapi import HTTPException

from agentvault_registry.routers import a2a_payment as a2a
from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import payout_outcome as po

SENDER = types.SimpleNamespace(id=7, did="did:theprotocol:sbx-a.example:held-sender", status="active",
                               mtls_enabled=False, spiffe_id=None)
RECEIVER = "did:theprotocol:sbx-b.example:payee"
# the TEG's refusal (core/funds_hold.refusal through core/error_handling): the code and the hold in `message`
HELD = {"error_code": "BIZ_FUNDS_HELD",
        "message": "agent_funds_held: the account's funds are held (hold fh_test1); nothing was moved",
        "detail": "A held account's units stay in it until the hold is released."}
DOWN = {"detail": "Internal Server Error"}


class _Scalars:
    def all(self):
        return []

    def first(self):
        return None


class _Res:
    def scalars(self):
        return _Scalars()

    def scalar_one_or_none(self):
        return None

    def first(self):
        return None

    def all(self):
        return []

    def scalar(self):
        return None


class _Db:
    async def execute(self, *a, **k):
        return _Res()

    async def commit(self):
        return None

    async def rollback(self):
        return None

    async def flush(self):
        return None

    def add(self, *a, **k):
        return None


class _Teg:
    """httpx.AsyncClient answering each POST from `script` ((status, body) pairs, in order); records the paths."""

    def __init__(self, script):
        self.script, self.posts = list(script), []

    def __call__(self, *a, **k):          # httpx.AsyncClient(...)
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *a, **k):
        self.posts.append(url.split("/api/v1", 1)[-1])
        status, body = self.script.pop(0)
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))


@pytest.fixture
def rail(monkeypatch):
    """Everything before the TEG call answers as for a reachable peer registry with the same unit; no pauses."""
    from agentvault_registry.routers import agent_locations
    from agentvault_registry.services import federation_license_gate, spawn_anchor, spiffe_canonical

    async def _none(*a, **k):
        return None

    async def _purse(db, agent, request):
        return agent, agent.did

    async def _resolve(db, did):
        return "teg-sbx-b", "registry-sbx-b"

    async def _trusted(db):
        return [{"name": "Registry-SBX-B", "url": "https://sbx-b.example"}]

    async def _ccy(db, target_peer=None):
        return ti._local_frame_currency()

    async def _td(db, **k):
        return "sbx-b.example"

    async def _token(agent_id, did, purpose=None):
        return "teg-token"

    async def _teg_url(rid):
        return "https://teg-sbx-b.example:8443"

    from tests._doubles import no_open_transfers
    no_open_transfers(monkeypatch)                            # no database: the list of the sends that are out (90-HS)
    monkeypatch.setattr(ti, "enforce_agent_spend", _none)
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", _purse)
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _resolve)
    monkeypatch.setattr(federation_license_gate, "assert_registry_not_quarantined", _none)
    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", _trusted)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(spiffe_canonical, "resolve_target_trust_domain", _td)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(ti, "_resolve_target_teg_url", _teg_url)
    monkeypatch.setattr(asyncio, "sleep", _none)              # the two-phase rail's backoff between attempts
    monkeypatch.setenv("PARTNER_TEGS", json.dumps([{"teg_id": "teg-sbx-b"}]))
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "sbx-a.example")

    def run(script, backend="2pc"):
        teg = _Teg(script)
        monkeypatch.setattr(ti.httpx, "AsyncClient", teg)
        attempt = types.SimpleNamespace(dispatched=False)
        attempt.mark_dispatched = lambda: setattr(attempt, "dispatched", True)
        req = ti.CrossRegistryTransferRequest(receiver_did=RECEIVER, amount="1.5")
        try:
            out = asyncio.run(ti._cross_registry_transfer_run(req, None, backend, SENDER, _Db(), attempt))
        except HTTPException as exc:
            out = exc
        return out, teg

    return run


def test_the_two_phase_rail_answers_a_held_sender_423_and_that_nothing_moved(rail):
    out, teg = rail([(423, HELD)])
    assert isinstance(out, HTTPException), out
    assert out.status_code == 423, (out.status_code, out.detail)
    assert "fh_test1" in out.detail and po.NO_FUNDS_MOVED in out.detail, out.detail
    assert po.error_moved_nothing(out.status_code, out.detail) is True     # the key is given back, not kept
    assert teg.posts == ["/cross-teg/transfer"]                             # refused once, not asked again


def test_a_held_answer_after_an_attempt_that_may_have_reached_the_teg_is_unknown(rail):
    # the first attempt answered a 5xx (its two-phase commit may have run); the second found the account held: the
    # money may have moved before the hold was placed, so the answer may not say that nothing moved
    out, teg = rail([(503, DOWN), (423, HELD)])
    assert isinstance(out, HTTPException) and out.status_code == 503, out
    assert po.OUTCOME_UNKNOWN in out.detail and po.NO_FUNDS_MOVED not in out.detail, out.detail
    assert po.error_moved_nothing(out.status_code, out.detail) is False    # kept under the key, answered again
    assert teg.posts == ["/cross-teg/transfer", "/cross-teg/transfer"]


def test_control_the_two_phase_rails_outage_answer_says_that_it_is_not_known(rail):
    # V0689 89-NT: a 5xx can follow a commit, so the outage answer names the transfer and says that nobody knows yet
    out, teg = rail([(500, DOWN), (500, DOWN)])
    assert isinstance(out, HTTPException) and out.status_code == 503, out
    assert out.detail.startswith(f"Cross-registry transfer service unavailable {po.OUTCOME_UNKNOWN}:"), out.detail
    assert "transfer_id=" in out.detail and po.NO_FUNDS_MOVED not in out.detail, out.detail
    assert po.error_moved_nothing(out.status_code, out.detail) is False


def _async_rail(monkeypatch, script):
    from agentvault_registry.services import spiffe_canonical

    async def _td(db, **k):
        return "sbx-b.example"

    monkeypatch.setattr(spiffe_canonical, "resolve_target_trust_domain", _td)
    teg = _Teg(script)
    monkeypatch.setattr(ti.httpx, "AsyncClient", teg)
    req = ti.CrossRegistryTransferRequest(receiver_did=RECEIVER, amount="1.5")
    try:
        out = asyncio.run(ti._cross_registry_transfer_async(
            xfer_req=req, current_agent=SENDER, sender_did=SENDER.did, target_teg_id="teg-sbx-b",
            target_registry_id="registry-sbx-b", target_peer=None, db=_Db()))
    except HTTPException as exc:
        out = exc
    return out, teg


def test_the_async_rail_answers_a_held_sender_423_and_that_nothing_moved(monkeypatch):
    out, teg = _async_rail(monkeypatch, [(423, HELD)])
    assert isinstance(out, HTTPException), out
    assert out.status_code == 423, (out.status_code, out.detail)
    assert "fh_test1" in out.detail and po.NO_FUNDS_MOVED in out.detail, out.detail
    assert po.error_moved_nothing(out.status_code, out.detail) is True
    assert teg.posts == ["/cross-teg/lock-async"]


def test_control_the_async_rails_failure_answer_is_unchanged(monkeypatch):
    out, _ = _async_rail(monkeypatch, [(500, DOWN)])
    assert isinstance(out, HTTPException) and out.status_code == 503, out
    assert out.detail == "TEG lock-async failure"


def test_control_a_local_transfer_keeps_its_held_answer():
    # the shared reading of the TEG's 423 (_held_refusal) answers a local transfer as before
    with pytest.raises(HTTPException) as e:
        ti._handle_teg_transfer_error(httpx.Response(423, json=HELD, request=httpx.Request("POST", "http://teg/x")))
    assert e.value.status_code == 423
    assert e.value.detail == f"{HELD['message']} {po.NO_FUNDS_MOVED}"


@pytest.mark.parametrize("status,detail,raised", [
    (423, f"{HELD['message']} {po.NO_FUNDS_MOVED}", "SettlementHeld"),       # what the cross-registry route answers a held sender
    (503, "Cross-registry transfer service unavailable", "SettlementNotKnown"),      # V0689 89-NE: this proves nothing
    (400, f"Transfer refused {po.NO_FUNDS_MOVED}", None),
])
def test_the_a2a_settle_to_a_payee_elsewhere_reads_the_routes_answer(monkeypatch, status, detail, raised):
    """The A2A settle reaches a payee on another registry through the cross-registry route: its 423 puts the token back
    (SettlementHeld), an answer that proves nothing keeps it settling (SettlementNotKnown), a proven refusal is a failed
    settlement (None)."""
    posted = []

    class _Client:
        async def post(self, url, **k):
            posted.append(url.rsplit("/api/v1", 1)[-1])
            return httpx.Response(status, json={"detail": detail}, request=httpx.Request("POST", url))

    async def _remote(db, did):
        return False

    monkeypatch.delenv("A2A_SETTLE_VIA_SMART_SEND", raising=False)
    monkeypatch.setattr(a2a, "_get_settle_client", lambda: _Client())
    monkeypatch.setattr(a2a, "_is_local_agent", _remote)

    async def go():
        return await a2a._settle_via_transfer("jwt", RECEIVER, a2a.Decimal("1.5"), _Db(), idempotency_key="a2a-k1")

    if raised:
        with pytest.raises(getattr(a2a, raised)) as e:
            asyncio.run(go())
        assert raised != "SettlementHeld" or "fh_test1" in str(e.value)
    else:
        assert asyncio.run(go()) is None
    assert posted == ["/teg/cross-registry-transfer"]
