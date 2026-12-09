"""V0677 77-K5 (design 7): the TEG states its own gates (the ledger gate, the partner rule) to its registry.

- GET /api/v1/gates answers how each gate is set, read by the function the gate decides with;
- it is a reader: the ledger gate lets it through in enforce with an unhealthy ledger, and it needs no database;
- it says nothing else: its closed key list, no reading of the ledger, no partner, no address.

RED control: run against the tree before the change: core/gates.py does not exist and the route answers 404.
V0683 83-ST: the statement also carries the five settings of core/gates.SETTING_KEYS (tests/test_gates_settings_v0683.py); the three
gates of this file are its first three keys, unchanged.
"""
from __future__ import annotations

import os

import pytest

for _k, _v in (("AVTP_SYSTEM_API_KEY", "x" * 40), ("TEG_TOKEN_SIGNING_KEY", "y" * 64)):
    os.environ.setdefault(_k, _v)  # the two secrets Settings refuses to start without (dummies, as CI's)

from fastapi.testclient import TestClient  # noqa: E402

from teg_core_service.core import ledger_gate as lg  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    from teg_core_service.main import app
    saved = lg.configured()
    yield TestClient(app)
    lg.configure(mode=saved["mode"], inert=saved["inert"])


@pytest.mark.parametrize("mode,inert,partner", [
    ("enforce", False, "enforce"), ("shadow", True, "shadow"), ("off", False, "off"),
])
def test_the_route_states_each_gate_as_it_is_set(client, monkeypatch, mode, inert, partner):
    lg.configure(mode=mode, inert=inert)
    monkeypatch.setenv("CROSS_TEG_PARTNER_RULE_MODE", partner)
    r = client.get("/api/v1/gates")
    assert r.status_code == 200
    from teg_core_service.core.gates import GATE_KEYS
    assert {k: r.json()[k] for k in GATE_KEYS} == {"ledger_gate_mode": mode, "ledger_gate_inert": inert, "partner_rule_mode": partner}


def test_the_gates_read_their_settings_the_way_they_decide(client, monkeypatch):
    # an unknown ledger gate value is served as shadow, an unknown or unset partner rule as enforce: the statement says
    # what the gate does, never the raw setting
    lg.configure(mode="sometimes", inert=False)
    monkeypatch.setenv("CROSS_TEG_PARTNER_RULE_MODE", "sometimes")
    body = client.get("/api/v1/gates").json()
    assert {k: body[k] for k in ("ledger_gate_mode", "ledger_gate_inert", "partner_rule_mode")} == {
        "ledger_gate_mode": "shadow", "ledger_gate_inert": False, "partner_rule_mode": "enforce"}
    monkeypatch.delenv("CROSS_TEG_PARTNER_RULE_MODE")
    assert client.get("/api/v1/gates").json()["partner_rule_mode"] == "enforce"


def test_it_is_a_reader_the_ledger_gate_passes_with_an_unhealthy_ledger(client, monkeypatch):
    lg.configure(mode="enforce", inert=False)

    async def _unhealthy():
        return {"state": "unhealthy", "reason": "test", "source": "test"}
    monkeypatch.setattr(lg, "verdict", _unhealthy)
    r = client.get("/api/v1/gates")
    assert r.status_code == 200 and r.json()["ledger_gate_mode"] == "enforce"
    assert ("GET", "/api/v1/gates") not in {(m, p) for _cls, m, p in lg.all_rows()}


def test_it_says_nothing_but_how_the_gates_are_set(client):
    from teg_core_service.core.gates import GATE_KEYS, STATEMENT_KEYS
    body = client.get("/api/v1/gates").json()
    assert tuple(body) == STATEMENT_KEYS and STATEMENT_KEYS[:3] == GATE_KEYS == ("ledger_gate_mode", "ledger_gate_inert", "partner_rule_mode")
    assert body["ledger_gate_mode"] in lg.MODES and isinstance(body["ledger_gate_inert"], bool)
