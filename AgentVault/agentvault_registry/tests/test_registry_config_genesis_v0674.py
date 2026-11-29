"""V0674 74-RF1b: the public registry-config states the genesis its own licence verifier is configured with (FEDERATION_GENESIS_TRUST_DOMAIN and, when pinned,
FEDERATION_GENESIS_CERT_HASH), so a console can verify a regulator's licence to the network's genesis from an anchor the REGULATOR does not supply: the trust domain of the
genesis to read, and the hash its certificate must have. The same functions the verifier reads (services/federation_licence.genesis_trust_domain / genesis_cert_pin).
Both are public values (a trust domain, the sha256 of a public certificate). RED before: registry-config named neither.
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


def test_registry_config_states_the_genesis_the_verifier_is_configured_with(registry_config, monkeypatch):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", "  SPIFFE://Genesis.Example.Org/ ")
    monkeypatch.setenv("FEDERATION_GENESIS_CERT_HASH", "  ABCDEF0123  ")
    c = registry_config()
    assert c["federation_genesis_trust_domain"] == "genesis.example.org"
    assert c["federation_genesis_cert_pin"] == "abcdef0123"
    from agentvault_registry.services import federation_licence as fl
    assert (fl.genesis_trust_domain(), fl.genesis_cert_pin()) == ("genesis.example.org", "abcdef0123")      # the functions the verifier reads


def test_unset_says_nothing_never_a_made_up_default(registry_config, monkeypatch):
    monkeypatch.delenv("FEDERATION_GENESIS_TRUST_DOMAIN", raising=False)
    monkeypatch.delenv("FEDERATION_GENESIS_CERT_HASH", raising=False)
    c = registry_config()
    assert c["federation_genesis_trust_domain"] is None
    assert c["federation_genesis_cert_pin"] is None


def test_a_genesis_without_a_pin_publishes_a_null_pin(registry_config, monkeypatch):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", "genesis.example.org")
    monkeypatch.delenv("FEDERATION_GENESIS_CERT_HASH", raising=False)
    c = registry_config()
    assert c["federation_genesis_trust_domain"] == "genesis.example.org"
    assert c["federation_genesis_cert_pin"] is None
