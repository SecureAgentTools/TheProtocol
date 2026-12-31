"""V0691 90-SM C7: a payout from the fee account leaves its line in the event store, and a press made again pays once.

The TEG moves the units; the registry is the side that emits TokensTransferred, with the TEG's transaction id. The
administrator's route hands the caller's Idempotency-Key on, and says "not known" when the answer got lost.
"""
from __future__ import annotations

import asyncio
import logging
from decimal import Decimal

import httpx
import pytest
from fastapi import HTTPException

from agentvault_registry.routers import admin_health as ah
from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import reward_funding

COLLECTOR = "teg:system:fee_collector"
TARGET = "did:theprotocol:net.example:44444444-4444-4444-4444-444444444444"
PAID = {"transaction_id": "tx-9", "status": "completed", "fee_collector_did": COLLECTOR, "amount": "3"}


class Emitter:
    def __init__(self, answer=True):
        self.received, self.answer = [], answer

    async def emit_tokens_transferred(self, **kw):
        self.received.append(kw)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def emitter(monkeypatch):
    held = Emitter()
    monkeypatch.setattr(reward_funding, "get_event_emitter", lambda: held)
    return held


def _ledger(monkeypatch, answer):
    posts = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, **k):
            posts.append((url, json, headers))
            if isinstance(answer, Exception):
                raise answer
            code, body = answer
            return httpx.Response(code, json=body)
    monkeypatch.setattr(ah.httpx, "AsyncClient", _Client)
    return posts


def _press(key="form-1"):
    return asyncio.run(ah.distribute_from_fee_collector(
        request={"target_agent_did": TARGET, "amount": "3", "reason": "manual_payout"}, idempotency_key=key, _admin=None))


def test_a_payout_is_emitted_once_with_the_tegs_transaction_id(monkeypatch, emitter):
    _ledger(monkeypatch, (200, PAID))
    assert _press() == PAID
    assert emitter.received == [{"from_agent": COLLECTOR, "to_agent": TARGET, "amount": "3", "transaction_id": "tx-9",
                             "memo": "fee_dist_manual_payout"}]


def test_the_line_names_a_typed_reason_by_a_code(monkeypatch, emitter):
    posts = _ledger(monkeypatch, (200, PAID))
    asyncio.run(ah.distribute_from_fee_collector(
        request={"target_agent_did": TARGET, "amount": "3", "reason": "for iris@example.org, as agreed"},
        idempotency_key=None, _admin=None))
    assert emitter.received[0]["memo"] == "fee_dist_other" and "iris" not in str(emitter.received)
    assert posts[0][1]["reason"] == "for iris@example.org, as agreed", "the ledger is given what was typed"


def test_the_callers_key_is_handed_on(monkeypatch, emitter):
    posts = _ledger(monkeypatch, (200, PAID))
    _press(key="form-1")
    assert posts[0][2]["Idempotency-Key"] == "form-1"


def test_a_press_without_a_key_sends_none(monkeypatch, emitter):
    posts = _ledger(monkeypatch, (200, PAID))
    _press(key=None)
    assert "Idempotency-Key" not in posts[0][2]


@pytest.mark.parametrize("answer", [False, RuntimeError("the store is away")], ids=["not-stored", "raises"])
def test_an_event_that_cannot_be_stored_does_not_change_the_answer(monkeypatch, emitter, answer):
    emitter.answer = answer
    _ledger(monkeypatch, (200, PAID))
    assert _press() == PAID


@pytest.mark.parametrize("answer", [httpx.ReadTimeout("15 s"), httpx.RemoteProtocolError("dropped"), (500, {"detail": "boom"}),
                                    (502, {"detail": "bad gateway"}), (200, "not the answer")],
                         ids=["timeout", "dropped", "500", "502", "200-unreadable"])
def test_a_lost_answer_is_told_as_not_known(monkeypatch, emitter, answer):
    _ledger(monkeypatch, answer)
    with pytest.raises(HTTPException) as said:
        _press()
    assert said.value.status_code == 503 and said.value.detail == ah.PAYOUT_NOT_KNOWN and emitter.received == []
    with pytest.raises(HTTPException) as keyless:                 # nothing to send again: a second send would pay twice
        _press(key=None)
    assert keyless.value.status_code == 503 and keyless.value.detail == ah.PAYOUT_NOT_KNOWN_NO_KEY
    assert "same key" not in keyless.value.detail and "outcome not known" in keyless.value.detail


@pytest.mark.parametrize("answer,code", [((400, {"detail": "Insufficient fee_collector balance"}), 400),
                                         (httpx.ConnectError("refused"), 503)], ids=["refused", "never-sent"])
def test_a_refusal_or_a_send_that_never_left_keeps_its_words(monkeypatch, emitter, answer, code):
    _ledger(monkeypatch, answer)
    with pytest.raises(HTTPException) as said:
        _press()
    assert said.value.status_code == code and said.value.detail != ah.PAYOUT_NOT_KNOWN and emitter.received == []


def _fee_back(monkeypatch, body):
    async def _post(client, url, **kw):
        return httpx.Response(200, json=body)
    monkeypatch.setattr(ti, "_teg_post_with_retry", _post)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: None)
    return asyncio.run(ti._fee_collector_distribute("fxroute:r1:fee-back", TARGET, Decimal("3"), "fee-back:route-r1"))


def test_the_fees_that_go_back_are_emitted_too(monkeypatch, emitter):
    assert _fee_back(monkeypatch, PAID) == ("tx-9", False, "")
    assert [(e["from_agent"], e["to_agent"], e["amount"], e["transaction_id"], e["memo"]) for e in emitter.received] == [
        (COLLECTOR, TARGET, "3", "tx-9", "fee_dist_route_refund_fee")]


def test_without_a_transaction_id_nothing_is_emitted_and_it_is_said(monkeypatch, emitter, caplog):
    with caplog.at_level(logging.WARNING):
        assert _fee_back(monkeypatch, {"status": "completed"}) == ("returned", False, "")
    assert emitter.received == [] and sum("no history line" in r.getMessage() for r in caplog.records) == 1
