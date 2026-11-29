"""V0677 77-HB5 (DESIGN_2026-11-25_AGENT_REACHABILITY.md, core line 7): the reachability reading on the agent's card, so a
peer shows what the home signed and never its own guess.

Measured at the V0676 cut: federated mirrors carry no liveness at all (discover documents "federated mirrors honestly
carry null"), so a peer could show nothing, or would have to guess from its own stamps, which it does not have for a
foreign agent. Now the home states its reading (77-HB3's: reachable, quiet, not reachable or unknown, never a cause) as a
home extension, at the same serve points and by the same rules as the bond, the enforcement state, the listing and the
organization (services/home_extensions.py), before the well-known card is signed.

77-HB3 (session-code, services/agent_reachability.py) now provides the reading, and reachability_card imports it directly
(a build without it fails the boot-import gate: test_agent_reachability_v0677.py). These tests stand in for it at the one
adapter, `reachability_card._reading_card_states`, with the contract HB3 serves
(`card_states(db, dids) -> {did: {"state", "since"}}`); tests/test_agent_reachability_v0677_db.py runs the real one
through the same derive path on a real Postgres.

RED on v0677/heartbeat-presence: services/reachability_card does not exist, no serve point states the block, an owner can
store one, and the ingest does not take a newly attached one. GREEN on v0677/reach-on-card.
"""
from __future__ import annotations

import importlib.abc
import importlib.util
import inspect
import json
import sys
import types

import pytest

DID = "did:theprotocol:eu.test:2b8c1d4e-0000-4000-8000-000000000001"
OTHER = "did:theprotocol:eu.test:2b8c1d4e-0000-4000-8000-000000000002"
HB3 = "agentvault_registry.services.agent_reachability"
URI = "https://theprotocol.cloud/extensions/v1/reachability"


def _uris(card):
    return [e.get("uri") for e in (card.get("extensions") or [])]


def _block(card):
    return next(e for e in card["extensions"] if e["uri"] == URI)


@pytest.fixture
def hb3(monkeypatch):
    """A stand-in for 77-HB3's reading at the card's one adapter, with the contract reachability_card calls."""
    from agentvault_registry.services import reachability_card as RC
    readings = {}
    calls = []

    async def card_states(db, dids):
        calls.append(tuple(dids))
        return {d: readings[d] for d in dids if d in readings}
    monkeypatch.setattr(RC, "_reading_card_states", card_states)
    from agentvault_registry.services import enforcement_propagation as ep
    from agentvault_registry.services import listing_propagation as lp
    from agentvault_registry.services import org_mark as om
    from agentvault_registry.services import reputation_bond as rb

    async def _none(db, did):
        return None

    async def _empty(db, dids, **kw):
        return {}
    for m in (rb, ep, lp, om):                  # the other home extensions state nothing here
        monkeypatch.setattr(m, "card_state", _none)
        monkeypatch.setattr(m, "card_states", _empty)
    monkeypatch.setattr(rb, "registry_display_name", lambda: "EU")
    return types.SimpleNamespace(readings=readings, calls=calls)


# ---------------------------------------------------------------------------------------------- the block

def test_the_block_carries_the_state_and_when_it_took_it_never_an_age():
    from agentvault_registry.services import reachability_card as RC
    card = RC.inject_extension({"name": "x"}, {"state": "not_reachable", "since": "2026-11-25T20:00:00+00:00",
                                                "registry": "EU", "age_s": 42, "cause": "DNS"})
    b = _block(card)
    assert b["required"] is False
    assert b["params"] == {"version": 1, "state": "not_reachable", "since": "2026-11-25T20:00:00+00:00", "registry": "EU"}


def test_only_a_known_word_is_stated_and_a_stale_block_is_replaced():
    from agentvault_registry.services import reachability_card as RC
    stale = RC.inject_extension({"name": "x"}, {"state": "reachable", "since": "2026-11-01T00:00:00+00:00", "registry": "EU"})
    assert RC.inject_extension(json.loads(json.dumps(stale)), {"state": "probably down"})["extensions"] == []
    assert RC.inject_extension(json.loads(json.dumps(stale)), None)["extensions"] == []
    now = RC.inject_extension(json.loads(json.dumps(stale)), {"state": "quiet", "since": None, "registry": "EU"})
    assert [e["params"]["state"] for e in now["extensions"]] == ["quiet"]


def test_a_mirror_reads_what_the_home_stated_and_nothing_else():
    from agentvault_registry.services import reachability_card as RC
    card = RC.inject_extension({"name": "x"}, {"state": "reachable", "since": "2026-11-25T20:00:00+00:00", "registry": "ASIA"})
    assert RC.extension_from_card(card) == {"state": "reachable", "since": "2026-11-25T20:00:00+00:00", "registry": "ASIA"}
    assert RC.extension_from_card(json.dumps(card))["state"] == "reachable"
    assert RC.extension_from_card({"extensions": [{"uri": URI, "params": {"state": "on fire"}}]}) is None
    assert RC.extension_from_card({"name": "no block"}) is None


# ---------------------------------------------------------------------------------------------- the home's reading

async def test_the_home_states_its_own_reading(hb3):
    from agentvault_registry.services import reachability_card as RC
    hb3.readings[DID] = {"state": "reachable", "since": "2026-11-25T20:00:00+00:00"}
    hb3.readings[OTHER] = {"state": "a guess"}
    got = await RC.card_states(None, [DID, OTHER, None, DID])
    assert got == {DID: {"state": "reachable", "since": "2026-11-25T20:00:00+00:00", "registry": "EU"}}
    assert hb3.calls == [(DID, OTHER)], "one call for the page, each DID once"


async def test_a_native_card_with_no_reading_yet_carries_no_block(hb3):
    """No reading for the agent (HB3 leaves it out): every serve point serves the card with no block, never a guess."""
    from agentvault_registry.services.home_extensions import derive_for_read
    out = await derive_for_read(None, {"name": "native", "extensions": [{"uri": URI, "params": {"state": "reachable"}}]}, DID)
    assert out == {"name": "native", "extensions": []}


def test_a_broken_reading_module_fails_the_cards_import_loudly(monkeypatch):
    """A missing dependency INSIDE the reading's module fails the card's import as loudly as the module's absence does
    (test_agent_reachability_v0677.py): a build cannot ship a card module that states nothing."""
    import agentvault_registry.services as pkg

    class _Loader(importlib.abc.Loader):
        def create_module(self, spec):
            return None

        def exec_module(self, module):
            raise ModuleNotFoundError("No module named 'some_dependency'", name="some_dependency")

    class _Finder(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            return importlib.util.spec_from_loader(name, _Loader()) if name == HB3 else None
    for mod in ("agent_reachability", "reachability_card"):
        monkeypatch.delitem(sys.modules, f"{pkg.__name__}.{mod}", raising=False)
        monkeypatch.delattr(pkg, mod, raising=False)
    monkeypatch.setattr(sys, "meta_path", [_Finder()] + sys.meta_path)
    with pytest.raises(ModuleNotFoundError) as e:
        importlib.import_module(f"{pkg.__name__}.reachability_card")
    assert e.value.name == "some_dependency"


# ---------------------------------------------------------------------------------------------- every serve point

async def test_a_native_read_states_it_and_a_mirror_keeps_its_homes_copy(hb3):
    from agentvault_registry.services import reachability_card as RC
    from agentvault_registry.services.home_extensions import derive_for_read
    hb3.readings[DID] = {"state": "not_reachable", "since": "2026-11-25T21:00:00+00:00"}
    out = await derive_for_read(None, {"name": "native"}, DID)
    assert _block(out)["params"]["state"] == "not_reachable" and _block(out)["params"]["registry"] == "EU"
    # the peer holds a reading for the same DID (it must not matter): the mirror shows what its home stated
    home_copy = RC.inject_extension({"name": "m", "federation_metadata": {"source_registry": "ASIA"}},
                                    {"state": "reachable", "since": "2026-11-25T19:00:00+00:00", "registry": "ASIA"})
    out = await derive_for_read(None, home_copy, DID)
    assert out is home_copy and _block(out)["params"]["state"] == "reachable"


async def test_the_list_twin_states_it_for_a_page(hb3):
    from agentvault_registry.services.home_extensions import derive_for_read_batch
    hb3.readings[DID] = {"state": "quiet", "since": None}
    items = [{"card_data": {"name": "a"}}, {"card_data": {"name": "b"}}]
    await derive_for_read_batch(None, items, [DID, OTHER])
    assert _block(items[0]["card_data"])["params"]["state"] == "quiet"
    assert URI not in _uris(items[1]["card_data"]), "no reading, no block: never a guess"


def test_an_owner_cannot_write_a_reading_the_home_never_made():
    from agentvault_registry.services.home_extensions import HOME_EXTENSION_URIS, strip_home_extensions
    assert URI in HOME_EXTENSION_URIS
    pay = {"uri": "https://theprotocol.cloud/extensions/v1/auth/a2a-payment", "params": {"base_rate": "5"}}
    owned = {"name": "x", "extensions": [pay, {"uri": URI, "params": {"state": "reachable"}}]}
    assert strip_home_extensions(owned)["extensions"] == [pay]


def test_the_signed_card_states_it_before_the_signature():
    from agentvault_registry.routers import agent_discovery
    src = inspect.getsource(agent_discovery)
    i_reach = src.find("_rc.inject_extension(stripped")
    i_sign = src.find("_sigs = await sign_agent_card(db, stripped)")
    assert i_reach != -1 and i_sign != -1 and i_reach < i_sign, "the reading must be inside what the home signs"


def test_the_federation_export_states_it_on_native_cards():
    from agentvault_registry.routers import federation_sync
    src = inspect.getsource(federation_sync)
    i_native = src.find("if not card_source and card.agent_did:")
    i_reach = src.find("_rc.inject_extension(export_card_data, _reach_card_state.get(card.agent_did))")
    i_next = src.find("# Include origin REGISTRY's geographic position")
    assert -1 not in (i_native, i_reach, i_next) and i_native < i_reach < i_next, "native cards only, beside the bond"
    assert "_reach_card_state = await _rc.card_states(" in src


def test_the_block_keeps_a_card_acceptable_to_a_fail_closed_peer_and_small():
    from agentvault_registry.routers.federation_sync import export_skip_reason
    from agentvault_registry.services import reachability_card as RC
    card = {"name": "Probe", "description": "d", "protocolVersion": "1.0", "version": "1.0.0",
            "humanReadableId": "probe-org/probe", "agentVersion": "1.0.0", "provider": {"name": "Probe Org"},
            "authSchemes": [{"scheme": "none"}],
            "supportedInterfaces": [{"url": "https://agent.example.org/a2a", "protocolBinding": "JSONRPC"}],
            "capabilities": {}, "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"], "skills": []}
    assert export_skip_reason(True, card) is None, "the control card must be acceptable before the block"
    with_block = RC.inject_extension(json.loads(json.dumps(card)), {
        "state": "not_reachable", "since": "2026-11-25T21:00:00.123456+00:00", "registry": "R" * 120})
    assert export_skip_reason(True, with_block) is None
    grew = len(json.dumps(with_block)) - len(json.dumps(card))
    assert grew < 512, f"the block added {grew} bytes"


# ---------------------------------------------------------------------------------------------- it travels

def test_a_mirror_takes_the_homes_first_block_without_a_newer_clock_and_only_that():
    from agentvault_registry.crud.crud_peer_registry import merge_new_fields, new_fields_offered
    from agentvault_registry.services import enforcement_propagation as ep
    from agentvault_registry.services import reachability_card as RC
    ours = {"name": "ours", "extensions": [ep.extension_entry({"status": "suspended", "since": "x", "registry": "EU"})]}
    theirs = RC.inject_extension({"name": "older copy"}, {"state": "reachable", "since": "2026-11-25T20:00:00+00:00",
                                                          "registry": "EU"})
    tags = new_fields_offered(ours, theirs)
    assert tags == ["reachability"]
    merged = merge_new_fields(ours, theirs, tags)
    assert merged["name"] == "ours" and ep.extension_from_card(merged)["status"] == "suspended"
    assert RC.extension_from_card(merged)["state"] == "reachable"
    # a mirror that already holds a reading takes a change only by the clock (the home touches its card)
    changed = RC.inject_extension({"name": "x"}, {"state": "not_reachable", "since": None, "registry": "EU"})
    assert "reachability" not in new_fields_offered(merged, changed)


async def test_a_change_of_reading_moves_the_homes_card(monkeypatch):
    from agentvault_registry.services import enforcement_propagation as ep
    from agentvault_registry.services import reachability_card as RC
    seen = []

    async def _touch(db, did):
        seen.append(did)
        return 1
    monkeypatch.setattr(ep, "touch_native_card_no_commit", _touch)
    assert await RC.on_reading_changed(None, DID) == 1 and seen == [DID]
