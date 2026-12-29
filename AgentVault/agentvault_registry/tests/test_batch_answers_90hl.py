"""90-HL: an item of a list of payments whose answer says nothing reads "unknown", keeps its transaction id and is counted on its own."""
from __future__ import annotations

import types

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.routers import teg_transactions as txs

TX = "2f1c1c2e-4a53-4f4e-9b0e-0d6a51f1a001"
UNSAID = "the ledger gave no answer " + "x" * 400 + f" (outcome not known) (transaction_id={TX})"
ANSWERS = {
    "1": {"transaction_id": "tx-1", "fee_amount": "0"},
    "2": HTTPException(status_code=400, detail="Insufficient balance"),
    "3": HTTPException(status_code=503, detail=UNSAID),
    "4": HTTPException(status_code=503, detail="The ledger does not answer, so the payment was not sent (no funds moved)"),
    "5": RuntimeError("the connection was lost"),
    "6": HTTPException(status_code=422, detail="Idempotency-Key 'k' is claimed on this endpoint by an earlier request"),
}


class _DB:
    async def execute(self, stmt):
        return types.SimpleNamespace(scalar_one_or_none=lambda: types.SimpleNamespace(
            did="did:theprotocol:sbx-a.example:payer", creator_developer_id=1))


@pytest.fixture(autouse=True)
def rail(monkeypatch):
    async def _transfer(*, transfer_request, request, current_agent, db, idempotency_key=None):
        answer = ANSWERS[transfer_request.amount]
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(ti, "transfer_teg_tokens", _transfer)
    monkeypatch.setattr(txs, "no_sign_in", lambda agent: None)


def _items(*amounts):
    return [{"from": "did:theprotocol:sbx-a.example:payer", "to": "did:theprotocol:sbx-a.example:payee", "amount": a} for a in amounts]


async def test_an_item_nobody_knows_the_end_of_reads_unknown_with_its_id_and_its_whole_error():
    out = await txs._run_batch_transfers(_items("1", "2", "3", "4", "5", "6"), types.SimpleNamespace(id=1), None, _DB())
    assert [r["status"] for r in out["results"]] == ["completed", "failed", "unknown", "failed", "unknown", "unknown"]
    assert (out["total"], out["succeeded"], out["failed"], out["unknown"]) == (6, 1, 2, 3)
    third = out["results"][2]
    assert third["transaction_id"] == TX and third["error"] == UNSAID
    assert out["results"][4]["transaction_id"] is None and "(outcome not known)" in out["results"][4]["error"]


async def test_the_second_route_counts_them_too():
    out = await txs.batch_transactions(None, {"transactions": _items("3") + [{"type": "stake"}]}, types.SimpleNamespace(id=1), _DB())
    assert (out["total"], out["succeeded"], out["failed"], out["unknown"]) == (2, 0, 1, 1)
    out = await txs.batch_transactions(None, {"transactions": [{"type": "stake"}]}, types.SimpleNamespace(id=1), _DB())
    assert (out["total"], out["failed"], out["unknown"]) == (1, 1, 0)
