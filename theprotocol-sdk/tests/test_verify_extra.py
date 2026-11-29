"""V0676 76-SK: the offline checkers say what to install, never a traceback.

The three checkers a regulator, an auditor or an organization runs from the command line (regulatory_certificate, audit_evidence,
distribution_report) verify Ed25519 signatures with the `cryptography` package, which is not one of the SDK's base dependencies. The built
0.12.0 wheel, installed alone in a clean environment, answered `python -m theprotocol.registry.regulatory_certificate ...` with a traceback
ending in "No module named 'cryptography'" (the release's own check, 2026-11-25), and the guides' commands are run exactly so. Now the package
has a `verify` extra (the same package `anp` brings), and each checker without it prints one line naming that extra and exits 2.

Red before: no `verify` extra; the certificate and evidence checkers raise, the report checker raises from its own ImportError."""
from __future__ import annotations

import builtins
import json
import pathlib
import re

import pytest

from theprotocol.registry import audit_evidence, distribution_report, regulatory_certificate

HINT = "pip install 'theprotocol-sdk[verify]'"


@pytest.fixture
def no_cryptography(monkeypatch):
    real = builtins.__import__

    def refuse(name, *a, **kw):
        if name == "cryptography" or name.startswith("cryptography."):
            raise ModuleNotFoundError("No module named 'cryptography'", name="cryptography")
        return real(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", refuse)


def test_the_package_has_a_verify_extra_that_brings_cryptography():
    text = (pathlib.Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()   # read plainly: tomllib is 3.11+, the floor is 3.10
    verify = re.search(r'^verify\s*=\s*\[([^\]]*)\]', text, re.M)
    everything = re.search(r'^all\s*=\s*\[([^\]]*)\]', text, re.M)
    assert verify and '"cryptography' in verify.group(1), verify and verify.group(1)
    assert everything and "verify" in everything.group(1), "the all extra brings the verify extra too"


def test_the_certificate_checker_names_the_extra(no_cryptography, tmp_path, capsys, monkeypatch):
    cert = tmp_path / "certificate.txt"
    cert.write_text("e30.e30.sig")
    monkeypatch.setattr(regulatory_certificate, "_get", lambda url: json.dumps({"certificate": "e30.e30.sig", "key": {}}))
    assert regulatory_certificate.main(["--subject", "frame.example", "--cert", str(cert), "--regulator", "reg.example",
                                        "--genesis", "gen.example"]) == 2
    assert HINT in capsys.readouterr().out


def test_the_evidence_checker_names_the_extra(no_cryptography, tmp_path, capsys):
    bundle = tmp_path / "bundle.json"
    bundle.write_text(json.dumps({"manifest": {}, "answers": []}))
    assert audit_evidence.main([str(bundle), "AAAA"]) == 2
    assert HINT in capsys.readouterr().out


def test_the_report_checker_names_the_extra(no_cryptography, tmp_path, capsys):
    doc, jwks = tmp_path / "report.json", tmp_path / "jwks.json"
    doc.write_text(json.dumps({"report": {}, "digest": "", "signature": {}}))
    jwks.write_text(json.dumps({"keys": []}))
    assert distribution_report.main([str(doc), str(jwks)]) == 2
    assert HINT in capsys.readouterr().out
