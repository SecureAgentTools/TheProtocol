"""V0682 82-S4 (F9): the passport switch has one reading, and the gateway keeper says which of its four inputs are off.

EXCHANGE_PASSPORT_ENABLED was read two ways. The venue's money paths (services/exchange_passport.py and the passport
routes in routers/exchange.py) take it as on only when it reads exactly "true", in any case; the gateway float keeper and
the registry card took "1", "yes" and "on" as well. So on a frame that wrote "yes", the keeper kept a gateway solvent for
a venue that refused every passport order, and the card told every peer that this home relays passport orders. Every
reader asks one function now (exchange_passport.passport_enabled).

The keeper runs only when four inputs are on: GATEWAY_KEEPER_ENABLED, the passport, TEG_API_BASE_URL and its console
toggle. Its admin status named two (the toggle and GATEWAY_KEEPER_ENABLED), so a frame without the passport switch or the
TEG URL read a keeper that was on and never ran. The status names all four now, which of them are off, and what the
worker did (started in this process, its roster row, its last cycle from the worker vitals). A keeper that does not
start is a roster row whose gate names the inputs that are off; it was no row at all.

No database: the keeper, the card, the relay route and the status route are called as the registry calls them, the
status with a stand-in session and the worker vitals replaced. RED on V0681 cut3 (3ccdaaf61): the keeper and the card
read "yes", "1", "on" and " true" as on; the card's cache fingerprint differs between spellings of one published value;
nine places read the switch themselves; the status has no inputs and no worker; a keeper whose passport is off leaves no
roster row. Controls: "true" in any case is on for the keeper and the card; unset and "false" are off; the venue's relay
refuses a "yes"; the keeper with all three env inputs on would run.
"""
from __future__ import annotations

import ast
import datetime as dt
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.background_tasks import gateway_float_keeper as gk
from agentvault_registry.background_tasks import vitals
from agentvault_registry.routers import exchange as exr
from agentvault_registry.services import exchange_service as svc
from agentvault_registry.services import registry_card_builder as rcb

SWITCH = "EXCHANGE_PASSPORT_ENABLED"
ON = ["true", "TRUE", "True"]
OFF_FOR_THE_VENUE = ["yes", "1", "on", " true", "Yes"]
SRC = Path(rcb.__file__).resolve().parents[1]          # .../agentvault_registry (the package)


def _set(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(SWITCH, raising=False)
    else:
        monkeypatch.setenv(SWITCH, value)


def _keeper_env(monkeypatch, passport, keeper="true", teg="https://eu-registry-nginx-teg:8443"):
    monkeypatch.setenv("GATEWAY_KEEPER_ENABLED", keeper)
    monkeypatch.setenv("TEG_API_BASE_URL", teg)
    _set(monkeypatch, passport)


def _card(monkeypatch, value):
    monkeypatch.delenv("EXCHANGE_ENABLED", raising=False)      # a dark venue still publishes passport_enabled
    _set(monkeypatch, value)
    return rcb._exchange_card_block()["passport_enabled"]


# ── one reading ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value", OFF_FOR_THE_VENUE)
def test_red_the_keeper_does_not_keep_a_gateway_for_a_passport_the_venue_refuses(monkeypatch, value):
    _keeper_env(monkeypatch, passport=value)
    assert gk.GatewayFloatKeeper()._should_run() is False


@pytest.mark.parametrize("value", OFF_FOR_THE_VENUE)
def test_red_the_card_does_not_claim_a_relay_the_venue_refuses(monkeypatch, value):
    assert _card(monkeypatch, value) is False


def test_red_the_cards_cache_fingerprint_follows_the_published_value(monkeypatch):
    monkeypatch.delenv("EXCHANGE_ENABLED", raising=False)
    fp = {}
    for value in ("true", "TRUE", "yes", "false", None):
        _set(monkeypatch, value)
        fp[value] = rcb._exchange_etag_fingerprint()
    assert fp["true"] == fp["TRUE"], fp                     # one published value, one fingerprint
    assert fp["yes"] == fp["false"] == fp[None], fp
    assert fp["true"] != fp["false"], fp                    # a flip still invalidates the peers' caches


def _reads_the_switch(node) -> bool:
    if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == SWITCH:
        f = node.func
        return (isinstance(f, ast.Attribute) and f.attr in ("getenv", "get")) or (isinstance(f, ast.Name) and f.id == "getenv")
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and node.slice.value == SWITCH:
        return True
    return False


def _readers(path: Path):
    """(line, enclosing function or None) of every read of the switch in one file."""
    out = []

    def walk(node, fn):
        for child in ast.iter_child_nodes(node):
            if _reads_the_switch(child):
                out.append((child.lineno, fn))
            walk(child, child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn)

    walk(ast.parse(path.read_text(encoding="utf-8")), None)
    return out


def test_red_every_reader_asks_the_one_function():
    passport_py = SRC / "services" / "exchange_passport.py"
    allowed, offenders = [], []
    for path in sorted(SRC.rglob("*.py")):
        if "static" in path.parts or "__pycache__" in path.parts:
            continue
        for line, fn in _readers(path):
            (allowed if (path == passport_py and fn == "passport_enabled") else offenders).append(
                f"{path.relative_to(SRC)}:{line}")
    assert offenders == [], offenders
    assert len(allowed) == 1, allowed                       # the one reading, inside passport_enabled


@pytest.mark.parametrize("value", ON)
def test_control_true_in_any_case_is_on_for_the_keeper_and_the_card(monkeypatch, value):
    _keeper_env(monkeypatch, passport=value)
    assert gk.GatewayFloatKeeper()._should_run() is True
    assert _card(monkeypatch, value) is True


@pytest.mark.parametrize("value", [None, "false", ""])
def test_control_unset_or_false_is_off_for_the_keeper_and_the_card(monkeypatch, value):
    _keeper_env(monkeypatch, passport=value)
    assert gk.GatewayFloatKeeper()._should_run() is False
    assert _card(monkeypatch, value) is False


async def test_control_the_venues_relay_refuses_a_yes(monkeypatch):
    _set(monkeypatch, "yes")
    route = getattr(exr.passport_place_order, "__wrapped__", exr.passport_place_order)   # past the rate limiter
    with pytest.raises(HTTPException) as e:
        await route(body=exr.PassportOrderRequest(venue_registry="v", listing="l", qty=1, price="1"), request=None,
                    current_agent=SimpleNamespace(did="did:theprotocol:nobody"), db=None)
    assert e.value.status_code == 503 and "Passport disabled" in str(e.value.detail)


# ── the keeper's status names its four inputs and what its worker did ───────────────────────────────────────────────
class _Result:
    def __init__(self, cfg):
        self.cfg = cfg

    def scalar_one_or_none(self):
        return self.cfg

    def all(self):
        return []

    def one(self):
        return (0, 0)


class _Session:
    """Every statement of the status route: the config row, the credits by status (none), the two sums (none)."""

    def __init__(self, cfg):
        self.cfg = cfg

    async def execute(self, stmt):
        return _Result(self.cfg)


def _cfg(enabled=True):
    return SimpleNamespace(enabled=enabled, buffer=Decimal("50"), deadband_pct=Decimal("10"),
                           max_move_per_cycle=Decimal("500"), source="treasury", check_interval_sec=60,
                           operator_mode="worker", updated_at=None, updated_by=None)


async def _status(monkeypatch, *, cfg, snapshot, running=None):
    async def _balance(_did):
        return Decimal("1000")

    async def _snapshot():
        return snapshot

    monkeypatch.setattr(svc, "mover", SimpleNamespace(agent_balance=_balance))
    monkeypatch.setattr(vitals, "snapshot", _snapshot)
    monkeypatch.setattr(gk, "_singleton", None if running is None else SimpleNamespace(running=running))
    return await exr.admin_gateway_keeper(request=None, _admin=None, db=_Session(cfg))


def _roster(state, *, enabled, gate=""):
    return {"roster_size": 1, "workers": [{"worker_id": "gateway_float_keeper", "enabled": enabled, "gate": gate,
                                           "state": state}]}


async def test_red_the_status_names_the_passport_as_the_input_that_is_off(monkeypatch):
    _keeper_env(monkeypatch, passport=None)
    body = await _status(monkeypatch, cfg=_cfg(enabled=True),
                         snapshot=_roster({}, enabled=False, gate=SWITCH))
    assert body["enabled"] is True                          # the toggle, as before: on
    assert body.get("inputs") == {"GATEWAY_KEEPER_ENABLED": True, SWITCH: False, "TEG_API_BASE_URL": True,
                                  "console_toggle": True}, body.get("inputs")
    assert body.get("inputs_off") == [SWITCH]
    assert body.get("worker", {}).get("started") is False and body["worker"]["declared"] is True
    assert body["worker"]["last_cycle_at"] is None and body["worker"]["vitals_read"] is True


async def test_red_the_status_reads_yes_as_the_venue_does(monkeypatch):
    _keeper_env(monkeypatch, passport="yes", teg="")
    body = await _status(monkeypatch, cfg=_cfg(enabled=False), snapshot=_roster({}, enabled=False))
    assert body.get("inputs_off") == [SWITCH, "TEG_API_BASE_URL", "console_toggle"], body.get("inputs_off")


async def test_red_the_status_carries_the_workers_last_cycle(monkeypatch):
    _keeper_env(monkeypatch, passport="true")
    at = dt.datetime(2026, 12, 5, 4, 0, tzinfo=dt.timezone.utc).isoformat()
    state = {"last_outcome": "ok", "last_cycle_at": at, "last_success_at": at, "last_error": "",
             "last_stats": '{"enabled": false, "reason": "config disabled"}'}
    body = await _status(monkeypatch, cfg=_cfg(enabled=False), snapshot=_roster(state, enabled=True), running=True)
    assert body.get("inputs_off") == ["console_toggle"], body.get("inputs_off")
    w = body.get("worker") or {}
    assert (w.get("started"), w.get("declared"), w.get("last_outcome"), w.get("last_cycle_at")) == (True, True, "ok", at), w
    assert w.get("last_error") is None and w.get("last_stats") == {"enabled": False, "reason": "config disabled"}


async def test_red_unread_vitals_are_unknown_never_fine(monkeypatch):
    _keeper_env(monkeypatch, passport="true")
    body = await _status(monkeypatch, cfg=_cfg(enabled=True), snapshot={"workers": [], "roster_size": 0,
                                                                       "error": "redis_unavailable"}, running=True)
    w = body.get("worker") or {}
    assert body.get("inputs_off") == [] and w.get("vitals_read") is False and w.get("declared") is None, body


# ── a keeper that does not start is a roster row naming the inputs that are off ─────────────────────────────────────
async def test_red_a_keeper_that_does_not_start_is_a_roster_row_naming_the_inputs_that_are_off(monkeypatch):
    _keeper_env(monkeypatch, passport=None, teg="")
    calls = []

    async def _register(worker_id, **kw):
        calls.append((worker_id, kw.get("enabled"), kw.get("gate")))

    monkeypatch.setattr(vitals, "register", _register)
    monkeypatch.setattr(gk, "_singleton", None)
    try:
        await gk.start_gateway_float_keeper()
        assert calls == [("gateway_float_keeper", False, f"{SWITCH} + TEG_API_BASE_URL")], calls
        assert gk._singleton is not None and gk._singleton.running is False and gk._singleton.task is None
    finally:
        await gk.stop_gateway_float_keeper()


def test_control_the_keeper_with_its_three_env_inputs_on_would_run(monkeypatch):
    _keeper_env(monkeypatch, passport="true")
    assert gk.GatewayFloatKeeper()._should_run() is True
