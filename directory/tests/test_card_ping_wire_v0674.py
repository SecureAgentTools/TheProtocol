"""V0674 74-X4: the two halves of the signed ping agree. The registry's own sender (agentvault_registry.services.directory_ping, signing with a
card key made by the registry's own keystore) builds the envelope; the Directory's own handler (directory/ping.handle) takes it with the key
set the registry publishes, and refuses it once a byte changes or under another registry's key.

REQUIRES_REGISTRY = True. The Directory image is built FROM a registry image; on one that predates V0674 the sender is absent and this module
is skipped by name (the receiver's own tests, test_card_ping_v0674.py, still run).
"""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

dp = pytest.importorskip("agentvault_registry.services.directory_ping",
                         reason="this image's registry predates V0674's ping sender (services/directory_ping)")

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import registry_card_keystore as ks  # noqa: E402

from directory import ping  # noqa: E402
from directory.store import Store  # noqa: E402

SPIFFE = "spiffe://sandbox-b.example.org/registry/sandbox-beta"
NAME, ORIGIN = "Sandbox Beta", "https://sandbox-b.example.org"


def _key(seq=1):
    pem, jwk = ks._generate_eddsa()
    row = models.RegistrySigningKey(registry_spiffe_id=SPIFFE, rotation_seq=seq, public_jwk=jwk, private_pem_encrypted=ks._encrypt_pem(pem),
                                    algorithm="EdDSA", expires_at=None)
    return row, dict(jwk, kid=f"{SPIFFE}#{seq}", alg="EdDSA", use="sig")    # the JWKS route's entry for it


def _sender_envelope(monkeypatch, row):
    async def current(db, spiffe_id):
        assert spiffe_id == SPIFFE
        return row
    monkeypatch.setattr(ks, "_current_key_row", current)
    return asyncio.run(dp.signed_ping(None, registry_name=NAME, spiffe_id=SPIFFE, card_etag="sha256:e2"))


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "d.db"))
    s.upsert_registry(name=NAME, trust_domain="sandbox-b.example.org", tier="sandbox", public_url="https://nginx-federation-b:8443",
                      verified=1, reason="ok", reachable=1, card_epoch="sha256:e1", hop=0, agents_indexed=0,
                      card_json=json.dumps({"identity": {"registry_name": NAME, "public_url": ORIGIN}}))
    return s


def _handle(store, env, jwk):
    scheduled = []

    async def fetch_jwks(url):
        assert url == ORIGIN + ping.JWKS_PATH
        return {"keys": [jwk]}
    status, body = asyncio.run(ping.handle(store, env, fetch_jwks=fetch_jwks, schedule=lambda reg: scheduled.append(reg["name"])))
    return status, body, scheduled


def test_one_kind_on_both_sides():
    assert dp.KIND == ping.KIND and dp.MIN_INTERVAL_SECONDS == ping.MIN_INTERVAL_SECONDS


def test_the_registry_s_ping_is_taken_by_the_index(monkeypatch, store):
    row, jwk = _key()
    env = _sender_envelope(monkeypatch, row)
    assert _handle(store, env, jwk) == (202, {"scheduled": True, "registry": NAME}, [NAME])


def test_a_changed_byte_or_another_key_is_refused(monkeypatch, store):
    row, jwk = _key()
    env = _sender_envelope(monkeypatch, row)
    changed = copy.deepcopy(env)
    changed["ping"]["card_etag"] = "sha256:e9"
    status, body, scheduled = _handle(store, changed, jwk)
    assert status == 403 and "not signed by Sandbox Beta's card key" in body["detail"] and scheduled == []
    _other_row, other_jwk = _key()                                          # same kid, another key: a forger's key set
    status, _body, scheduled = _handle(store, env, other_jwk)
    assert status == 403 and scheduled == []
