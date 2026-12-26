"""V0688 87-FU: a typed reason has its limit at the door, and the limit says the number.

A peer's deactivation took any length of reason while the column that keeps it holds 64, and a fund sent to a partner network's treasury took any length
while the row's message (a column of 256) holds it with the target and the id. A longer one was an error after the audit row was kept, or before anything
moved; now the request is refused at the door with the number in the answer (422, "at most 64 characters"), and nothing is written.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentvault_registry.routers import admin_federation, teg_integration
from agentvault_registry import security


def test_the_peer_deactivation_refuses_a_reason_over_64_at_the_door(monkeypatch):
    app = FastAPI()
    called = []

    async def _db():
        called.append("db")
        yield None
    app.dependency_overrides[admin_federation.get_db] = _db
    for dep in _admin_flag_dependencies(admin_federation.deactivate_peer_registry):
        app.dependency_overrides[dep] = lambda: type("A", (), {"id": 1})()
    app.include_router(admin_federation.router, prefix="/api/v1")
    c = TestClient(app, raise_server_exceptions=False)
    r = c.post("/api/v1/admin/federation/peers/5/deactivate", params={"reason": "x" * 65})
    assert r.status_code == 422, r.text
    assert "64" in r.text and "at most" in r.text
    ok = c.post("/api/v1/admin/federation/peers/5/deactivate", params={"reason": "x" * 64})
    assert ok.status_code != 422, "a reason of exactly 64 is not refused at the door"


def _admin_flag_dependencies(fn):
    from fastapi.dependencies.utils import get_dependant
    out = []

    def walk(d):
        for s in d.dependencies:
            if s.call is not None and s.call is not admin_federation.get_db:
                out.append(s.call)
            walk(s)
    walk(get_dependant(path="/x", call=fn))
    return out


def test_the_registrys_partner_fund_request_refuses_a_reason_over_64():
    base = dict(target_registry="Registry B", amount="1")
    teg_integration.CrossTEGTreasuryFundRequest(**base, reason="x" * 64)
    with pytest.raises(ValidationError) as e:
        teg_integration.CrossTEGTreasuryFundRequest(**base, reason="x" * 65)
    assert "64" in str(e.value)
