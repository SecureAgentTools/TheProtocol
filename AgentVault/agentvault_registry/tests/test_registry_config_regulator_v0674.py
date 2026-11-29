"""V0674 74-RF1: the public registry-config states whether this registry is a regulator frame (REGULATOR_ROLE_ENABLED, the switch the regulator routes read through
services/regulator_role.enabled), so the console lists its Regulator page in the navigation only where it exists. RED before: registry-config named no such field.
"""
from __future__ import annotations

import asyncio

import pytest


@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [("true", True), ("1", True), ("yes", True), ("ON", True), ("false", False), ("", False), ("off", False), ("maybe", False)])
def test_registry_config_states_whether_this_registry_is_a_regulator(registry_config, monkeypatch, value, want):
    from agentvault_registry.services import regulator_role as _rr

    async def claim_held(db=None):                                    # V0675 75-RS: a held licence carrying the claim; the switch decides
        return _rr.enabled()
    monkeypatch.setattr(_rr, "holds_role", claim_held)
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", value)
    assert registry_config()["regulator_role_enabled"] is want
    from agentvault_registry.services import regulator_role
    assert regulator_role.enabled() is want                              # the function the regulator routes read


def test_unset_is_off(registry_config, monkeypatch):
    monkeypatch.delenv("REGULATOR_ROLE_ENABLED", raising=False)
    assert registry_config()["regulator_role_enabled"] is False


# V0675 75-RS: the config says whether this frame HOLDS the role (the switch AND its held frame licence carrying the claim, services/regulator_role.holds_role),
# not the switch alone: a frame with the switch on and no such licence answers 409 no_role, and its console must not ask.
@pytest.mark.parametrize("holds", [True, False])
def test_v0675_the_config_says_true_only_where_the_frame_holds_the_role(registry_config, monkeypatch, holds):
    from agentvault_registry.services import regulator_role
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")

    async def holds_role(db=None):
        return holds
    monkeypatch.setattr(regulator_role, "holds_role", holds_role, raising=False)
    assert registry_config()["regulator_role_enabled"] is holds                 # red before: true for both (the switch alone)


def test_v0675_the_signing_switch_alone_makes_no_regulator_frame(registry_config, monkeypatch):
    monkeypatch.delenv("REGULATOR_ROLE_ENABLED", raising=False)
    monkeypatch.setenv("REGULATOR_CLAIM_SIGNING_ENABLED", "true")               # a genesis signing a claim (EU at Rosa's standup)
    assert registry_config()["regulator_role_enabled"] is False
