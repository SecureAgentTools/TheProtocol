"""V0683 83-ST item 1: the TEG's gates statement names the five settings the registry's switch view could not read.

TEG_FEDERATION_LICENCE_MODE, TEG_FUNDS_HOLD_MODE, TEG_MTLS_REQUIRED, TEG_ONBOARDING_MINT_ENABLED and TEG_TESTING_FAUCET_ENABLED are decided
inside the TEG. GET /api/v1/gates now states how each is set, each read by the function the TEG decides with:
  federation_licence_mode  core/licence_gate.effective_mode      funds_hold_mode        core/funds_hold.mode
  mtls_required            core/internal_auth.teg_mtls_required  test_faucet_enabled    api/v1/endpoints_token._testing_faucet_enabled
  onboarding_mint_mounted  api/v1/api.ONBOARDING_MINT_MOUNTED (the mount decision, taken once when the app is built)
It says only a mode word from a closed list or on/off; the route and its audience are unchanged.

RED control: on the parent the statement has three keys, so every test that names a fifth-key fails (KeyError / key list), and the mount
test fails because api.py has no recorded decision.
"""
from __future__ import annotations

import importlib
import os

import pytest

for _k, _v in (("AVTP_SYSTEM_API_KEY", "x" * 40), ("TEG_TOKEN_SIGNING_KEY", "y" * 64)):
    os.environ.setdefault(_k, _v)

from fastapi.testclient import TestClient  # noqa: E402

from teg_core_service.core import gates  # noqa: E402
from teg_core_service.core import licence_gate as lic  # noqa: E402

FIVE = gates.SETTING_KEYS


@pytest.fixture
def client():
    from teg_core_service.main import app
    return TestClient(app)


def _stated(client):
    r = client.get("/api/v1/gates")
    assert r.status_code == 200
    return r.json()


def test_the_statement_names_the_five_and_keeps_the_three_first():
    assert FIVE == ("federation_licence_mode", "funds_hold_mode", "mtls_required", "onboarding_mint_mounted", "test_faucet_enabled")
    assert gates.STATEMENT_KEYS == gates.GATE_KEYS + FIVE
    assert gates.GATE_KEYS == ("ledger_gate_mode", "ledger_gate_inert", "partner_rule_mode")


# ── each setting, read by the function the TEG decides with

@pytest.mark.parametrize("raw,state_mode,want", [
    ("enforce", "off", "enforce"), ("observe", "enforce", "observe"), ("off", "enforce", "off"),
    ("ENFORCE ", "off", "enforce"),                     # the reader strips and lowers it
    ("follow", "enforce", "enforce"), (None, "observe", "observe"),   # follow (the default) takes the registry's mode
    ("sometimes", "enforce", "enforce"),                # a word that is no mode is follow, as the gate reads it
])
def test_federation_licence_mode_is_what_the_gate_acts_in(client, monkeypatch, raw, state_mode, want):
    if raw is None:
        monkeypatch.delenv("TEG_FEDERATION_LICENCE_MODE", raising=False)
    else:
        monkeypatch.setenv("TEG_FEDERATION_LICENCE_MODE", raw)
    monkeypatch.setitem(lic._STATE, "mode", state_mode)
    monkeypatch.setitem(lic._STATE, "loaded_at", 123.0)
    assert _stated(client)["federation_licence_mode"] == want == lic.effective_mode()


def test_federation_licence_mode_follow_before_the_registry_was_read_is_off(client, monkeypatch):
    monkeypatch.delenv("TEG_FEDERATION_LICENCE_MODE", raising=False)
    monkeypatch.setitem(lic._STATE, "mode", "enforce")
    monkeypatch.setitem(lic._STATE, "loaded_at", 0.0)
    assert _stated(client)["federation_licence_mode"] == "off"      # what the gate does until it has read, not what the registry holds


@pytest.mark.parametrize("raw,want", [(None, "off"), ("off", "off"), ("shadow", "shadow"), ("enforce", "enforce"), (" Enforce ", "enforce"),
                                      ("sometimes", "shadow")])   # any other value is served as shadow, as the hold reads it
def test_funds_hold_mode_is_the_holds_own_reading(client, monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv("TEG_FUNDS_HOLD_MODE", raising=False)
    else:
        monkeypatch.setenv("TEG_FUNDS_HOLD_MODE", raw)
    assert _stated(client)["funds_hold_mode"] == want


@pytest.mark.parametrize("raw,want", [(None, False), ("false", False), ("0", False), ("true", True), ("TRUE", True), (" yes ", True), ("1", True),
                                      ("on", True), ("enabled", False), ("", False)])
def test_mtls_required_is_the_readers_reading(client, monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv("TEG_MTLS_REQUIRED", raising=False)
    else:
        monkeypatch.setenv("TEG_MTLS_REQUIRED", raw)
    assert _stated(client)["mtls_required"] is want


@pytest.mark.parametrize("raw,want", [(None, False), ("false", False), ("true", True), ("Yes", True), ("1", True), ("on", True), ("y", False), ("", False)])
def test_the_test_faucet_is_the_endpoints_reading(client, monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv("TEG_TESTING_FAUCET_ENABLED", raising=False)
    else:
        monkeypatch.setenv("TEG_TESTING_FAUCET_ENABLED", raw)
    assert _stated(client)["test_faucet_enabled"] is want


# ── the mount decision

def _onboarding_routes(router):
    """The onboarding paths the router serves, read from the app's OpenAPI as tests/test_d8_onboarding_mint_flag.py reads them (a router does not
    keep a flat list of what it includes)."""
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    return sorted(p for p in app.openapi()["paths"] if p.startswith("/api/v1/onboarding/"))


@pytest.fixture
def api_module():
    """teg_core_service.api.v1.api, left as it was imported once the test is over (the app main built keeps its own router)."""
    from teg_core_service.api.v1 import api as mod
    saved_env = os.environ.get("TEG_ONBOARDING_MINT_ENABLED")
    yield mod
    if saved_env is None:
        os.environ.pop("TEG_ONBOARDING_MINT_ENABLED", None)
    else:
        os.environ["TEG_ONBOARDING_MINT_ENABLED"] = saved_env
    importlib.reload(mod)


@pytest.mark.parametrize("raw,mounted", [(None, False), ("false", False), ("true", True), ("1", True), ("YES", True), ("on", True), ("", False), ("maybe", False)])
def test_the_mount_decision_is_recorded_where_it_is_taken_and_follows_the_routes(api_module, monkeypatch, raw, mounted):
    if raw is None:
        monkeypatch.delenv("TEG_ONBOARDING_MINT_ENABLED", raising=False)
    else:
        monkeypatch.setenv("TEG_ONBOARDING_MINT_ENABLED", raw)
    mod = importlib.reload(api_module)
    assert mod.ONBOARDING_MINT_MOUNTED is mounted
    assert bool(_onboarding_routes(mod.api_router)) is mounted, "the recorded decision is the mount, not a second reading"
    assert mod.onboarding_mint_enabled() is mounted


def test_the_statement_says_what_is_mounted_not_what_the_environment_reads_later(client, monkeypatch):
    """The decision is taken when the app is built: an environment edited afterwards, with no restart, changes nothing the TEG does."""
    from teg_core_service.api.v1 import api as mod
    mounted = mod.ONBOARDING_MINT_MOUNTED
    monkeypatch.setenv("TEG_ONBOARDING_MINT_ENABLED", "false" if mounted else "true")
    assert _stated(client)["onboarding_mint_mounted"] is mounted
    monkeypatch.setattr(mod, "ONBOARDING_MINT_MOUNTED", not mounted)
    assert _stated(client)["onboarding_mint_mounted"] is (not mounted), "it reads the recorded decision"


# ── what the statement carries

def test_the_five_are_a_word_from_a_closed_list_or_a_boolean_and_nothing_else(client, monkeypatch):
    # settings that hold values which must never be stated: the statement is words and booleans, whatever the environment holds
    monkeypatch.setenv("TEG_FEDERATION_LICENCE_MODE", "super-secret-value-1234")
    monkeypatch.setenv("TEG_FUNDS_HOLD_MODE", "super-secret-value-5678")
    monkeypatch.setenv("TEG_MTLS_REQUIRED", "super-secret-value-9012")
    body = _stated(client)
    assert tuple(body) == gates.STATEMENT_KEYS
    assert body["federation_licence_mode"] in lic._MODES and body["funds_hold_mode"] in ("off", "shadow", "enforce")
    for k in ("mtls_required", "onboarding_mint_mounted", "test_faucet_enabled", "ledger_gate_inert"):
        assert isinstance(body[k], bool), k
    assert "super-secret" not in str(body)


def test_the_route_and_its_audience_are_unchanged(client):
    from teg_core_service.main import app
    routes = [r for r in app.routes if getattr(r, "path", None) == "/api/v1/gates"]
    assert len(routes) == 1 and set(routes[0].methods) == {"GET"}
    assert routes[0].dependant.dependencies == [], "no dependency was added (or removed): the statement's audience is what it was"
    assert not [r for r in app.routes if getattr(r, "path", "").startswith("/api/v1/gates/")]


def test_it_is_still_a_reader_the_ledger_gate_lets_through(client):
    from teg_core_service.core import ledger_gate as lg
    assert ("GET", "/api/v1/gates") not in {(m, p) for _cls, m, p in lg.all_rows()}
