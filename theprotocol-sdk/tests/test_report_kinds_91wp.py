"""The offline check reads every kind of report a registry signs, the periodic one of an organization included.

The registry signs all of them the same way (agentvault_registry.services.distribution_report.sign): canonical JSON of
{registry_spiffe_id, kind, subject, digest} with its card key. The periodic report names its signed time `issued_at`.
"""
import base64
import hashlib
import json

import pytest

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from theprotocol.registry import distribution_report as dr
from theprotocol.registry import verify_distribution_envelope

SPIFFE = "spiffe://periodic.test/registry/periodic"
KID = f"{SPIFFE}#1"


def _canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


KEY = Ed25519PrivateKey.generate()
JWK = {"kty": "OKP", "crv": "Ed25519", "kid": KID,
       "x": _b64(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))}


def _periodic(**over):
    report = {"kind": "compliance.pack.report", "report_version": 1, "organization": "org-1", "pack": "eu", "number": 1,
              "previous": None, "issued_at": "2027-01-03T09:00:00+00:00", "rules": {}, "decisions": {}, "rooms": {},
              "treasury": {"state": "not_measured"}, **over}
    envelope = {"envelope_version": 1, "registry_spiffe_id": SPIFFE, "kind": report["kind"],
                "subject": "organization:org-1/pack:eu/report:1", "digest": hashlib.sha256(_canonical(report)).hexdigest(),
                "report": report}
    envelope["signature"] = {"alg": "EdDSA", "kid": KID, "signed_canonical": list(dr.SIGNED_PATHS),
                             "value": _b64(KEY.sign(_canonical({p: envelope[p] for p in dr.SIGNED_PATHS})))}
    return envelope


def _archive(until="2027-02-01T00:00:00+00:00"):
    return {"archive_version": 1, "keys": [{**JWK, "alg": "EdDSA", "use": "sig", "state": "retired",
                                            "window": {"from": "2027-01-01T00:00:00+00:00", "until": until}}]}


def test_the_periodic_report_of_an_organization_verifies():
    r = verify_distribution_envelope(_periodic(), {"keys": [JWK]})
    assert r.ok is True, r.reason
    assert (r.kind, r.subject, r.changes) == ("compliance.pack.report", "organization:org-1/pack:eu/report:1", None)


def test_a_changed_one_and_another_key_do_not():
    env = _periodic()
    env["report"]["number"] = 2
    assert verify_distribution_envelope(env, {"keys": [JWK]}).reason == "digest"
    assert verify_distribution_envelope(_periodic(), {"keys": []}).reason == "no_key"
    env = _periodic()
    env["subject"] = "organization:org-2/pack:eu/report:1"
    assert verify_distribution_envelope(env, {"keys": [JWK]}).reason == "signature"


def test_a_retired_key_is_judged_by_the_time_the_report_was_issued():
    assert verify_distribution_envelope(_periodic(), {"keys": []}, _archive()).ok
    assert verify_distribution_envelope(_periodic(), {"keys": []}, _archive("2027-01-03T08:59:59+00:00")).reason == "outside_window"


def test_a_kind_no_registry_signs_is_still_refused():
    assert verify_distribution_envelope(_periodic(kind="compliance.pack.summary"), {"keys": [JWK]}).reason == "kind"


def test_the_command_line_says_what_it_checked(tmp_path, capsys):
    doc, jwks = tmp_path / "report.json", tmp_path / "jwks.json"
    doc.write_text(json.dumps(_periodic()))
    jwks.write_text(json.dumps({"keys": [JWK]}))
    assert dr.main([str(doc), str(jwks)]) == 0
    said = capsys.readouterr().out
    assert said.startswith("VALID: compliance.pack.report organization:org-1/pack:eu/report:1,") and "change" not in said
