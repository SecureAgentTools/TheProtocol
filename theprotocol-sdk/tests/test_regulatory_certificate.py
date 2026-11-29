"""V0674 74-SV (order gwo_d2188b1c3c6e660924656852; 71-RG4's finding 5): a regulatory certificate verified OFFLINE with the SDK
(theprotocol.registry.regulatory_certificate), from public documents only: the network genesis's licence document, the regulator's licence
document, the authority's binding on its own domain and the regulator's withdrawal list. No account, no registry code.

The fixture builds a complete, valid set from fresh keys (the shapes the registry serves: services/federation_licence, regulator_role,
regulatory_certificates); every check then meets one bad input and fails, and the good set passes all of them. 74-DM's mark is checked too:
a demonstration regulator's certificate says so in the report, and one without the mark fails.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json

import pytest

pytest.importorskip("cryptography")
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402

from theprotocol.registry import regulatory_certificate as rcv  # noqa: E402

GEN, REG, SUBJ = "genesis.test", "regulator.test", "frame.test"
NOW = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def jwk(priv) -> dict:
    raw = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {"kty": "OKP", "crv": "Ed25519", "x": b64u(raw)}


def thumb(j: dict) -> str:
    return b64u(hashlib.sha256(json.dumps({"crv": j["crv"], "kty": j["kty"], "x": j["x"]}, sort_keys=True, separators=(",", ":")).encode()).digest())


def jws(payload: dict, priv, typ: str) -> str:
    h = b64u(json.dumps({"alg": "EdDSA", "typ": typ, "kid": thumb(jwk(priv))}, separators=(",", ":")).encode())
    p = b64u(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    return f"{h}.{p}.{b64u(priv.sign(f'{h}.{p}'.encode()))}"


def world(**over):
    """A valid set of public documents, with `over` changing one input (each keyword names what it breaks)."""
    gpriv, rpriv, apriv = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    other = Ed25519PrivateKey.generate()
    ts = lambda d: int((NOW + dt.timedelta(days=d)).timestamp())  # noqa: E731
    iso = lambda d: (NOW + dt.timedelta(days=d)).isoformat()      # noqa: E731
    root = jws({"type": "genesis", "sub": {"trust_domain": GEN}, "key": jwk(gpriv), "exp": None},
               other if over.get("root_signer") else gpriv, "tp-licence+jws")
    genesis_doc = {"trust_domain": GEN, "certificate": root, "key": jwk(gpriv)}
    bind_payload = {"kind": "tp.regulator.binding.v1", "trust_domain": over.get("binding_td", REG), "licence_key": thumb(jwk(rpriv)),
                    "valid_until": iso(over.get("binding_days", 300))}
    bsig = (other if over.get("binding_signer") else apriv).sign(json.dumps(bind_payload, sort_keys=True, separators=(",", ":"), default=str).encode())
    binding = {"payload": bind_payload, "key": jwk(apriv), "signature": {"kid": thumb(jwk(apriv)), "value": b64u(bsig)}}
    bsha = hashlib.sha256(json.dumps(binding, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()).hexdigest()
    claim = {"kind": "public_authority", "jurisdictions": ["DE"], "domains": ["financial"], "authority": "A (test)",
             "binding": {"domain": "authority.test", "sha256": bsha}}
    if over.get("demonstration_claim"):
        claim["demonstration"] = True
    lic_payload = {"type": "frame", "sub": {"trust_domain": REG, "name": "Regulator"}, "iss": {"trust_domain": GEN, "licence": hashlib.sha256(root.encode()).hexdigest()},
                   "key": jwk(rpriv), "exp": ts(over.get("licence_days", 200))}
    if not over.get("no_claim"):
        lic_payload["roles"] = {"regulator": claim}
    lic = jws(lic_payload, other if over.get("licence_signer") else gpriv, "tp-licence+jws")
    regulator_doc = {"trust_domain": REG, "certificate": lic}
    cert_payload = {"kind": "tp.regulatory.certificate.v1", "subject": {"trust_domain": SUBJ, "name": "Frame"},
                    "regulator": {"trust_domain": REG, "licence_hash": over.get("licence_hash", hashlib.sha256(lic.encode()).hexdigest()),
                                  "binding_sha256": over.get("cert_binding_sha", bsha)},
                    "permitted_actions": ["fiat.lane"], "jurisdiction": over.get("jurisdiction", "DE"), "domain": "financial",
                    "issued_at": iso(-10), "expires_at": iso(over.get("cert_days", 80)), "co_hosted": False, "decided_by_role": "owner"}
    if over.get("demonstration_cert"):
        cert_payload["demonstration"] = True
    cert = jws(cert_payload, rpriv, "tp-regulatory-certificate+jws")
    if over.get("tamper"):
        h, p, s = cert.split(".")
        raw = bytearray(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        raw[len(raw) // 2] ^= 1
        cert = f"{h}.{b64u(bytes(raw))}.{s}"
    withdrawn = [{"hash": hashlib.sha256(cert.encode()).hexdigest(), "at": iso(-1)}] if over.get("withdrawn") else []
    wl = jws({"kind": "tp.regulatory.withdrawals.v1", "issuer": REG, "withdrawn": withdrawn}, other if over.get("list_signer") else rpriv,
             "tp-regulatory-withdrawals+jws")
    return dict(certificate=cert, genesis_licence=genesis_doc, regulator_licence=regulator_doc, binding=json.dumps(binding),
                withdrawal_list={"list": wl}, subject_trust_domain=over.get("subject", SUBJ), now=NOW)


def test_a_good_certificate_passes_every_check():
    r = rcv.verify_certificate(**world())
    assert r.ok, [c for c in r.checks if not c.ok]
    assert [c.id for c in r.checks] == list(rcv.CHECK_IDS) and len(r.checks) == 16
    assert r.demonstration is False


BAD = [
    ("genesis_root", {"root_signer": True}),
    ("licence_signed", {"licence_signer": True}),
    ("licence_current", {"licence_days": -1}),
    ("claim", {"no_claim": True}),
    ("signature", {"tamper": True}),
    ("licence_named", {"licence_hash": "0" * 64}),
    ("subject", {"subject": "another.test"}),
    ("covers", {"jurisdiction": "FR"}),
    ("binding_signature", {"binding_signer": True}),
    ("binding_recorded", {"cert_binding_sha": "1" * 64}),
    ("binding_names", {"binding_td": "another.test"}),
    ("binding_current", {"binding_days": -1}),
    ("not_expired", {"cert_days": -1}),
    ("withdrawals_signed", {"list_signer": True}),
    ("not_withdrawn", {"withdrawn": True}),
    ("demonstration_mark", {"demonstration_claim": True}),
]


@pytest.mark.parametrize("check, over", BAD, ids=[c for c, _ in BAD])
def test_each_check_fails_on_its_one_bad_input(check, over):
    r = rcv.verify_certificate(**world(**over))
    assert not r.ok
    assert r.check(check).ok is False, [(c.id, c.ok, c.detail) for c in r.checks]


def test_a_demonstration_regulators_marked_certificate_passes_and_says_demonstration():
    r = rcv.verify_certificate(**world(demonstration_claim=True, demonstration_cert=True))
    assert r.ok and r.demonstration is True
    assert any("DEMONSTRATION" in line for line in r.lines())


def test_it_never_raises_on_junk_and_says_why():
    for junk in ("", "not.a.jws", "a.b", None):
        r = rcv.verify_certificate(**{**world(), "certificate": junk})
        assert not r.ok and r.check("signature").ok is False
    r = rcv.verify_certificate(**{**world(), "binding": "{not json"})
    assert not r.ok and r.check("binding_signature").ok is False


def test_the_report_reads_as_lines_with_a_verdict():
    lines = rcv.verify_certificate(**world()).lines()
    assert lines[-1].startswith("OFFLINE VERIFY PASSED (16 of 16)"), lines[-1]
    bad = rcv.verify_certificate(**world(withdrawn=True)).lines()
    assert bad[-1].startswith("OFFLINE VERIFY FAILED (15 of 16)") and "not_withdrawn" in bad[-1], bad[-1]
