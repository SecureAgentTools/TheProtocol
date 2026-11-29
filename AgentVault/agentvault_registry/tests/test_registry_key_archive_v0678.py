"""V0678 78-JA (Guild gwo_a0ddc184e7eacd6d5624fd64): a retired signing key stays available to verify what it signed.

The one rule (services/registry_key_archive.key_from_archive), the archive document, the ballot verifier's fallback, and a
retired key's private half. RED before: no archive module, no window, no fallback (a ballot whose key left the JWKS was
"the caller's key set does not carry this kid" for good), and every retired private half kept.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentvault_registry.services import federation_ballot as fb
from agentvault_registry.services import registry_card_keystore as ks
from agentvault_registry.services import registry_key_archive as rka
from agentvault_registry.services.registry_card_signer_impl import _canonical_bytes

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 11, 1, tzinfo=UTC)          # key #1 first signs
T1 = dt.datetime(2026, 11, 10, tzinfo=UTC)         # key #1 retires, key #2 starts
KID1 = "spiffe://b.test/registry/Beta#1"
KID2 = "spiffe://b.test/registry/Beta#2"


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _jwk(key: Ed25519PrivateKey, kid: str) -> dict:
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {"kty": "OKP", "crv": "Ed25519", "x": _b64u(pub), "kid": kid}


def _row(seq, created, *, retired=None, expires=None, revoked=None, reason=None, key=None):
    jwk = _jwk(key or Ed25519PrivateKey.generate(), "x")
    jwk.pop("kid")
    return SimpleNamespace(registry_spiffe_id="spiffe://b.test/registry/Beta", rotation_seq=seq, public_jwk=jwk,
                           algorithm="EdDSA", created_at=created, retired_at=retired, expires_at=expires,
                           revoked_at=revoked, revoked_reason=reason, private_pem_encrypted="plain:never-read")


def _archive(*rows):
    return json.loads(json.dumps(rka.archive_document(rows)))        # as a reader receives it: plain JSON


# ── the archive document ─────────────────────────────────────────────

def test_the_archive_holds_retired_and_revoked_keys_with_their_windows_and_no_private_half():
    current = _row(3, T1 + dt.timedelta(days=5))
    retired = _row(2, T1, retired=T1 + dt.timedelta(days=5), expires=T1 + dt.timedelta(days=12))
    revoked = _row(1, T0, retired=T1, expires=T1, revoked=T1 + dt.timedelta(days=1), reason="the laptop was stolen")
    doc = _archive(current, retired, revoked)
    by = {k["kid"]: k for k in doc["keys"]}
    assert set(by) == {"spiffe://b.test/registry/Beta#2", KID1}, "the key that signs now is not archived"
    assert by["spiffe://b.test/registry/Beta#2"]["state"] == "retired"
    assert by["spiffe://b.test/registry/Beta#2"]["window"] == {"from": (T1).isoformat(), "until": (T1 + dt.timedelta(days=5)).isoformat()}
    assert by[KID1]["state"] == "revoked" and by[KID1]["revoked_reason"] == "the laptop was stolen"
    assert "never-read" not in json.dumps(doc) and "private" not in json.dumps(doc), "the archive never carries a private half"
    assert all(k["alg"] == "EdDSA" and k["use"] == "sig" and k["x"] for k in doc["keys"])


# ── the one rule ─────────────────────────────────────────────────────

def test_a_retired_key_verifies_only_a_record_signed_inside_its_window():
    doc = _archive(_row(1, T0, retired=T1, expires=T1 + dt.timedelta(days=7)))
    inside = (T0 + dt.timedelta(days=3)).isoformat()
    assert rka.key_from_archive(KID1, doc, inside)[1] == "in_window"
    assert rka.key_from_archive(KID1, doc, T0.isoformat())[1] == "in_window", "the window's first instant is inside"
    assert rka.key_from_archive(KID1, doc, T1.isoformat())[1] == "in_window", "the rotation's instant is inside"
    after = (T1 + dt.timedelta(seconds=1)).isoformat()
    assert rka.key_from_archive(KID1, doc, after) == (None, rka.OUTSIDE_WINDOW), "a record dated after its key retired"
    before = (T0 - dt.timedelta(seconds=1)).isoformat()
    assert rka.key_from_archive(KID1, doc, before) == (None, rka.OUTSIDE_WINDOW), "a record dated before its key existed"


def test_a_revoked_key_verifies_nothing_whatever_the_time():
    doc = _archive(_row(1, T0, retired=T1, expires=T1, revoked=T1, reason="compromised"))
    assert rka.key_from_archive(KID1, doc, (T0 + dt.timedelta(days=1)).isoformat()) == (None, rka.REVOKED)


def test_a_record_without_a_zoned_signed_time_and_an_unknown_kid_are_refused():
    doc = _archive(_row(1, T0, retired=T1, expires=T1))
    assert rka.key_from_archive(KID1, doc, None) == (None, rka.NO_SIGNED_TIME)
    assert rka.key_from_archive(KID1, doc, "2026-11-05T12:00:00") == (None, rka.NO_SIGNED_TIME), "no zone, no time"
    assert rka.key_from_archive(KID2, doc, T0.isoformat()) == (None, rka.NO_KEY)
    assert rka.key_from_archive(KID1, {"keys": "nope"}, T0.isoformat()) == (None, rka.NO_KEY)
    broken = {"keys": [{"kid": KID1, "state": "retired", "window": {"from": "x"}}]}
    assert rka.key_from_archive(KID1, broken, T0.isoformat()) == (None, rka.MALFORMED)


# ── the ballot verifier ──────────────────────────────────────────────

def _envelope(key, kid, cast_at):
    b = fb.build_ballot(proposal_id="5f1c0b9e-0000-4000-8000-0000000000d2", host={"trust_domain": "a.test", "name": "Alpha"},
                        voter={"trust_domain": "b.test", "name": "Beta"}, choice="for", basis={"mode": "operator"},
                        cast_at=cast_at)
    return {"ballot": b, "alg": "EdDSA", "kid": kid, "signature": _b64u(key.sign(_canonical_bytes(b)))}


def test_the_ballot_verifier_falls_back_to_the_archive_only_when_the_jwks_lacks_the_key():
    old, new = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    jwks = {"keys": [_jwk(new, KID2)]}                           # key #1 has left the JWKS
    doc = _archive(_row(1, T0, retired=T1, expires=T1 + dt.timedelta(days=7), key=old))
    inside = _envelope(old, KID1, T0 + dt.timedelta(days=2))
    assert fb.verify_envelope(inside, jwks, caller_td="b.test") == (False, fb.NO_KID), "no archive given: as before"
    assert fb.verify_envelope(inside, jwks, caller_td="b.test", archive=doc) == (True, "verified")
    after = _envelope(old, KID1, T1 + dt.timedelta(hours=1))      # a holder of the retired key, after its retirement
    ok, why = fb.verify_envelope(after, jwks, caller_td="b.test", archive=doc)
    assert not ok and "outside its key's window" in why
    forged = dict(inside, ballot={**inside["ballot"], "choice": "against"})
    assert fb.verify_envelope(forged, jwks, caller_td="b.test", archive=doc) == (False, "the signature does not verify")
    current = _envelope(new, KID2, T1 + dt.timedelta(days=1))
    assert fb.verify_envelope(current, jwks, caller_td="b.test", archive={"keys": []}) == (True, "verified"), \
        "a key in the JWKS verifies as before; the archive is not asked"


def test_the_ballot_verifier_refuses_a_revoked_key_and_a_key_the_archive_does_not_hold():
    old = Ed25519PrivateKey.generate()
    revoked = _archive(_row(1, T0, retired=T1, expires=T1, revoked=T1, reason="compromised", key=old))
    env = _envelope(old, KID1, T0 + dt.timedelta(days=2))
    assert fb.verify_envelope(env, {"keys": []}, caller_td="b.test", archive=revoked) == \
        (False, "the ballot's key is revoked: it verifies nothing")
    ok, why = fb.verify_envelope(env, {"keys": []}, caller_td="b.test", archive={"keys": []})
    assert not ok and "neither does its archive" in why


def test_an_archived_key_of_another_registry_never_verifies_this_callers_ballot():
    old = Ed25519PrivateKey.generate()
    doc = _archive(_row(1, T0, retired=T1, expires=T1, key=old))
    env = _envelope(old, "spiffe://c.test/registry/C#1", T0 + dt.timedelta(days=2))
    assert fb.verify_envelope(env, {"keys": []}, caller_td="b.test", archive=doc) == \
        (False, "the kid is not a registry card key of the caller's trust domain")


# ── the private half ─────────────────────────────────────────────────

def test_a_retired_or_revoked_key_signs_nothing():
    gone = SimpleNamespace(registry_spiffe_id="spiffe://b.test/registry/Beta", rotation_seq=1, private_pem_encrypted=None,
                           revoked_at=None)
    with pytest.raises(ks.RetiredKeyError):
        ks.load_private_key(gone)
    pem, _jwk_ = ks._generate_eddsa()
    revoked = SimpleNamespace(registry_spiffe_id="spiffe://b.test/registry/Beta", rotation_seq=2,
                              private_pem_encrypted=ks._encrypt_pem(pem), revoked_at=T1)
    with pytest.raises(ks.RetiredKeyError):
        ks.load_private_key(revoked)
    live = SimpleNamespace(registry_spiffe_id="spiffe://b.test/registry/Beta", rotation_seq=3,
                           private_pem_encrypted=ks._encrypt_pem(pem), revoked_at=None)
    assert ks.load_private_key(live) is not None
