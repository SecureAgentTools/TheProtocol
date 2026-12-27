"""V0689 89-NT: only an act that was carried out counts as done.

A registry that only watches (shadow) records a relayed act and applies nothing. The same act, sent again under the same key once it applies
such acts, is carried out; before, the record made it "already applied" for ever. On a REAL PostgreSQL, through the federation door.
"""
from __future__ import annotations

import os

import pytest

URL = os.getenv("ORGS_TEST_DB", "")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry.services import contract_xframe as xf  # noqa: E402
from tests._treaty_contracts import contract, contract_world, create, relay  # noqa: E402,F401  (fixture)
from tests._treaty_guild import guild_world  # noqa: E402,F401  (fixture)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)


async def test_an_act_only_recorded_is_carried_out_when_it_comes_again(contract_world, monkeypatch):
    w = contract_world
    cid = await create(w)
    monkeypatch.setattr(xf, "mode", lambda: "shadow")
    watched = await relay(w, cid, "offer.accept", key="one-key")
    assert (watched["applied"], watched["reason"]) == (False, "shadow_mode")
    assert (await contract(w, cid))["status"] == "offered"

    monkeypatch.setattr(xf, "mode", lambda: "enforce")
    carried = await relay(w, cid, "offer.accept", key="one-key")
    assert carried["applied"] is True, carried
    assert (await contract(w, cid))["status"] == "agreed"

    again = await relay(w, cid, "offer.accept", key="one-key")      # carried out: now it counts
    assert (again["applied"], again["reason"]) == (False, "already_applied")
