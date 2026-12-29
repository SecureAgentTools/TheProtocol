"""90-HL: the registry's question about a move id, put to the ledger's own route.

The registry's other tests only know a model of the ledger. Here the body the registry builds goes through the real route (its request
model, core/move_ids and its response model), and the registry reads the real answer. Only the ledger's rows are stood in for.
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import subprocess
import sys
from decimal import Decimal

import httpx
import pytest

from agentvault_registry.routers import teg_integration as ti

_TEG_SRC = pathlib.Path(__file__).resolve().parents[2] / "agentvault_teg_layer_mvp" / "src"
TX = "2f1c1c2e-4a53-4f4e-9b0e-0d6a51f1a001"
PAYER, PAYEE = "did:theprotocol:sbx-a.example:payer", "did:theprotocol:sbx-a.example:payee"

# the ledger's token router in a process of its own (the ledger and the registry register metrics under the same names), with one
# transaction table of at most one row: reads stdin, prints the route's answer and what it wrote
_ROUTE = r"""
import datetime as dt, json, sys, types
from decimal import Decimal
from fastapi import FastAPI
from fastapi.testclient import TestClient
from teg_core_service.api.auth import verify_admin_key
from teg_core_service.api.v1 import endpoints_token
from teg_core_service.database.db_session import get_db

asked = json.load(sys.stdin)


class Rows:
    def __init__(self, row):
        self.row, self.written = None, []
        if row:
            self.row = types.SimpleNamespace(**{**row, "amount": Decimal(row["amount"]), "fee_amount": Decimal(row["fee_amount"]),
                                                "timestamp": dt.datetime.fromisoformat(row["timestamp"])})

    def query(self, *columns):
        return self

    def filter(self, *a):
        return self

    def first(self):
        return self.row

    def execute(self, statement, *a, **k):
        values = statement.compile().params if hasattr(statement, "compile") else {}
        if "transaction_id" in values:
            self.written.append({k: str(v) for k, v in values.items()})
            self.row = types.SimpleNamespace(attached_message=None, **{k: values[k] for k in (
                "transaction_id", "status", "sender_agent_id", "receiver_agent_id", "amount", "fee_amount", "timestamp", "error_message")})

    def commit(self):
        pass


rows = Rows(asked["row"])
app = FastAPI()
app.include_router(endpoints_token.router, prefix=asked["prefix"])
app.dependency_overrides[verify_admin_key] = lambda: True
app.dependency_overrides[get_db] = lambda: rows
answer = TestClient(app).post(asked["path"], json=asked["body"])
print("ANSWER " + json.dumps({"status": answer.status_code, "body": answer.json(), "written": rows.written}))
"""


class Ledger:
    """What the registry's client reaches: its body goes to the ledger's route, the route's answer comes back."""

    def __init__(self):
        self.row, self.written = None, []

    async def post(self, url, *a, json=None, **k):
        return await asyncio.to_thread(self._route, url, json)

    def _route(self, url, body):
        # the two settings the ledger refuses to start without (the question uses neither), and a database it never connects to
        env = {**os.environ, "PYTHONPATH": str(_TEG_SRC), "DATABASE_URL": "postgresql://nobody:nothing@127.0.0.1:1/none",
               "AVTP_SYSTEM_API_KEY": "ci-dummy-0123456789abcdef0123456789abcdef",
               "TEG_TOKEN_SIGNING_KEY": "ci-dummy-0123456789abcdef0123456789abcdef"}
        asked = {"prefix": f"{ti.TEG_API_V1_PREFIX}/token", "path": httpx.URL(url).path, "body": body, "row": self.row}
        run = subprocess.run([sys.executable, "-c", _ROUTE], input=_dumps(asked), capture_output=True, text=True, env=env, timeout=120)
        said = [line for line in run.stdout.splitlines() if line.startswith("ANSWER ")]
        assert said, f"the ledger's route did not answer: {run.stderr[-2000:]}"
        out = _loads(said[-1][len("ANSWER "):])
        self.written += out["written"]
        return httpx.Response(out["status"], json=out["body"], request=httpx.Request("POST", url))


_dumps, _loads = json.dumps, json.loads       # `json` is a parameter's name in Ledger.post


def made(amount="1.5", fee="0.01", status="completed"):
    return {"transaction_id": TX, "status": status, "sender_agent_id": PAYER, "receiver_agent_id": PAYEE, "amount": amount,
            "fee_amount": fee, "timestamp": "2026-12-27T12:00:00+00:00", "attached_message": "hello", "error_message": None}


@pytest.fixture()
def ledger(monkeypatch):
    rows = Ledger()
    monkeypatch.setattr(ti, "_get_teg_client", lambda: rows)
    monkeypatch.setattr(ti, "TEG_API_BASE_URL", "http://ledger.test")
    monkeypatch.setattr(ti, "_LEDGER_TAKES_IDS", None)
    return rows


async def test_the_first_question_is_answered_none_and_closes_nothing(ledger):
    assert await ti.ledger_takes_ids() is True
    assert ledger.written == []


async def test_a_move_that_was_made_is_read_from_the_routes_answer(ledger):
    ledger.row = made()
    word, facts = await ti.ledger_move_outcome(TX, PAYER, PAYEE, "1.5", "0.01", close=True)
    assert word == "moved" and ledger.written == []
    out = ti.local_payment_answer(TX, PAYER, PAYEE, facts, "98.5")
    assert (out["transaction_id"], out["status"], out["sender_agent_id"], out["receiver_agent_id"], out["new_sender_balance"],
            out["attached_message"]) == (TX, "completed", PAYER, PAYEE, "98.5", "hello")
    assert (Decimal(out["amount"]), Decimal(out["fee_amount"])) == (Decimal("1.5"), Decimal("0.01"))
    assert out["timestamp"].startswith("2026-12-27T12:00:00")


async def test_another_amount_under_the_id_is_another_move(ledger):
    ledger.row = made(amount="7")
    word, _ = await ti.ledger_move_outcome(TX, PAYER, PAYEE, "1.5", "0.01", close=True)
    assert word == "other_move"


async def test_the_closing_question_is_answered_never_and_writes_the_closing_row(ledger):
    word, _ = await ti.ledger_move_outcome(TX, PAYER, PAYEE, "1.5", "0.01", close=True)
    [row] = ledger.written
    assert word == "never" and (row["transaction_id"], row["sender_agent_id"], row["receiver_agent_id"]) == (TX, PAYER, PAYEE)
    assert (Decimal(row["amount"]), Decimal(row["fee_amount"])) == (Decimal("1.5"), Decimal("0.01"))
