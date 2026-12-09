"""V0682 82-S1: the TEG's dispute resolution is retired, so it can neither destroy units nor book them as a transfer.

POST /api/v1/disputes/{id}/resolve lowered the defendant's balance by `penalty_amount`, credited nobody and booked no
ledger kind; the TEG files an unknown kind as a transfer, so the supply check would still read delta 0 while units were
gone. The registry has refused to forward it since V0545, which left only this TEG's own admin identity able to call it.
Retired: the route answers 410 before it opens the database, so no statement can move a unit. A dispute's status moves
through POST /admin/disputes/{id}/update_status (no value); a penalty is the registry's slash, which books its own kind.

Through FastAPI on the real dispute router; the database is a double that records any use. RED on v0681/cut3
(3ccdaaf61): the route queries the database and debits the defendant.
"""
import ast
import pathlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from teg_core_service.api.v1 import endpoints_dispute as ep
from teg_core_service.core.security import verify_admin_token
from teg_core_service.database.db_session import get_db

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "teg_core_service" / "api" / "v1" / "endpoints_dispute.py"


class TouchedDatabase(Exception):
    pass


class RecordingDB:
    """Any use of the session is a step towards moving units: record it and stop."""

    def __init__(self):
        self.used = []

    def __getattr__(self, name):
        self.used.append(name)
        raise TouchedDatabase(name)


@pytest.fixture
def client():
    db = RecordingDB()

    def _db():
        yield db

    app = FastAPI()
    app.include_router(ep.router, prefix="/api/v1/disputes")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[verify_admin_token] = lambda: True
    return TestClient(app, raise_server_exceptions=False), db


def test_an_admin_resolution_with_a_penalty_is_refused_before_the_database_opens(client):
    c, db = client
    r = c.post("/api/v1/disputes/d-123/resolve",
               params={"resolution": "RESOLVED_FAVOR_INITIATOR", "penalty_amount": "5"})
    assert r.status_code == 410, r.text
    assert "retired" in r.json()["detail"].lower()
    assert db.used == []


def test_every_resolution_is_refused_the_same_way(client):
    c, db = client
    for resolution in ("RESOLVED_FAVOR_RESPONDENT", "RESOLVED_NO_ACTION", "REJECTED", "anything"):
        r = c.post("/api/v1/disputes/d-123/resolve", params={"resolution": resolution})
        assert r.status_code == 410 and "retired" in r.json().get("detail", "").lower(), (resolution, r.text)
    r = c.post("/api/v1/disputes/d-123/resolve")                             # no parameters at all: still retired
    assert r.status_code == 410 and "retired" in r.json().get("detail", "").lower(), r.text
    assert db.used == []


def test_the_retired_route_holds_no_statement_that_reads_or_moves_a_balance():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "resolve_dispute")
    body = [s for s in fn.body if not (isinstance(s, ast.Expr) and isinstance(getattr(s, "value", None), ast.Constant))]
    assert len(body) == 1 and isinstance(body[0], ast.Raise), "the retired route's only statement is its refusal"
    names = {getattr(n, "attr", None) or getattr(n, "id", None) for n in ast.walk(fn)}
    assert not names & {"token_balance", "audited_balance", "TEGTransaction", "AgentTEGProfile", "commit", "query"}
    assert "db" not in {a.arg for a in fn.args.args + fn.args.kwonlyargs}, "the retired route opens no session"


def test_the_route_stays_registered_so_a_caller_reads_retired_not_a_missing_dispute():
    paths = {(r.path, m) for r in ep.router.routes for m in getattr(r, "methods", ())}
    assert ("/{dispute_id}/resolve", "POST") in paths
    # control: the status route that moves no value is still there
    assert ("/admin/disputes/{dispute_log_id}/update_status", "POST") in paths
