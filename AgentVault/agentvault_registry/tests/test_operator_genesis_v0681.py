"""V0681 80-OG (order gwo_0a67a51757f388777a8658b7): an operator's /public/registry-config states the genesis it already follows, so its
own console's Verify door (and the card's plates) can check a regulator's licence to it.

Found by 80-SC on 2026-11-30: on a cloud operator's own console a certificate read CANNOT BE CHECKED HERE ("the regulator's licence, to
the genesis"). The console checks against the genesis its own registry-config names; EU and ASIA name it (their env), no operator does,
sandbox or production. An operator already follows its parent's root: install_from_parent verifies the genesis certificate the parent
hands over and stores it as the `root` (federation_licence.py, "an operator follows its frame"). services/federation_licence.stated_genesis
states that root (its trust domain, its hash as the pin) when no env names a network. It is a read for the console only: configured(),
the licence sync worker and every verdict keep reading the env, so nothing on the server starts judging peers (setting the env on an
operator would, session-lead 2026-11-30 seq 4287).
RED before: stated_genesis did not exist and registry-config read the env alone (null on every operator).
"""
import ast
import pathlib
from types import SimpleNamespace

import pytest

from agentvault_registry.services import federation_licence as fl

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
ROOT = SimpleNamespace(role="root", type="genesis", sub_trust_domain="Sandbox-A.theprotocol.cloud", hash="5c8fdcde5283ff93" + "0" * 48,
                       state="active")


@pytest.fixture
def operator(monkeypatch):
    """An operator with no network env: OPERATOR_DID set (the provisioner's), FEDERATION_GENESIS_* unset, licensing off."""
    for k in ("FEDERATION_GENESIS_TRUST_DOMAIN", "FEDERATION_GENESIS_CERT_HASH", "FEDERATION_LICENCE_MODE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:op-test")
    held = {"root": ROOT}

    async def _get_cert(db, role):
        return held.get(role)
    monkeypatch.setattr(fl, "get_cert", _get_cert)
    return held


async def test_an_operator_states_the_genesis_of_the_root_it_follows_with_no_env(operator):
    assert await fl.stated_genesis(object()) == ("sandbox-a.theprotocol.cloud", ROOT.hash)


async def test_it_states_nothing_without_a_genesis_root(operator):
    operator["root"] = None
    assert await fl.stated_genesis(object()) == (None, None)
    operator["root"] = SimpleNamespace(**{**vars(ROOT), "type": "frame"})     # a root row that is not a genesis certificate names none
    assert await fl.stated_genesis(object()) == (None, None)


async def test_an_unreadable_table_states_nothing(operator, monkeypatch):
    async def _boom(db, role):
        raise RuntimeError("db down")
    monkeypatch.setattr(fl, "get_cert", _boom)
    assert await fl.stated_genesis(object()) == (None, None)


async def test_the_env_still_wins_and_a_frame_without_it_states_nothing(operator, monkeypatch):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", "eu.theprotocol.cloud")
    monkeypatch.setenv("FEDERATION_GENESIS_CERT_HASH", "E8" * 32)
    assert await fl.stated_genesis(object()) == ("eu.theprotocol.cloud", "e8" * 32)
    monkeypatch.delenv("FEDERATION_GENESIS_TRUST_DOMAIN")
    monkeypatch.delenv("FEDERATION_GENESIS_CERT_HASH")
    monkeypatch.delenv("OPERATOR_DID")                                          # a frame with no network named: nothing, as before
    assert await fl.stated_genesis(object()) == (None, None)


async def test_configured_stays_false_and_the_licence_worker_still_checks_nothing(operator):
    """The guards: stating the genesis must not configure a network here. Measured by the forbidden way of doing it (setting the env
    inside stated_genesis): both turn red (the hand-in names the mutation)."""
    assert await fl.stated_genesis(object()) == ("sandbox-a.theprotocol.cloud", ROOT.hash)
    assert fl.configured() is False
    assert fl.genesis_trust_domain() == ""
    summary = await fl.refresh_frame_cycle(None, peers=[], fetch_json=None)
    assert "nothing checked" in " ".join(summary.get("notes") or []), summary


def test_registry_config_states_both_fields_from_stated_genesis():
    tree = ast.parse((SRC / "main.py").read_text())
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "stated_genesis" in names
    src = (SRC / "main.py").read_text()
    assert '"federation_genesis_trust_domain": _fed_licence.genesis_trust_domain()' not in src
    assert '"federation_genesis_cert_pin": _fed_licence.genesis_cert_pin()' not in src
