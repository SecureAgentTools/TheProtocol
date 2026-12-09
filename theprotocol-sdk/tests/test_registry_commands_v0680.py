"""V0680 80-SW: `python -m theprotocol.registry.<command>` runs without runpy's RuntimeWarning, and every exported name still imports.

runpy warns when the module it is asked to run is already in sys.modules once its package has been imported. The package's
__init__ imported acceptance, audit_evidence, distribution_report and regulatory_certificate, the four modules the docs give a
command for, so each command printed "RuntimeWarning: 'theprotocol.registry.<module>' found in sys.modules after import of package
'theprotocol.registry', but prior to execution of ..." above its verdict (80-TA's shots 6 and 7). The package now imports those four
on first use of a name they export (PEP 562), and the names the package exports are the same.
RED before: importing the package loaded the four modules, and every command's stderr carried the warning.
"""
import copy
import json
import os
import pathlib
import subprocess
import sys

import pytest

import theprotocol
import theprotocol.registry as registry

SRC = str(pathlib.Path(theprotocol.__file__).resolve().parents[1])
COMMANDS = ("acceptance", "audit_evidence", "distribution_report", "regulatory_certificate")
# what the package exported before V0680, name for name: nothing is dropped or added
EXPORTED = {
    "PlanResult", "verify_approval_plan", "SIGNED_CANONICAL_PATHS", "compute_total_cost", "extract_signed_payload", "extract_paths",
    "verify_registry_card", "verify_distribution_envelope", "VerifyResult", "verify_audit_evidence", "make_audit_evidence_bundle",
    "EvidenceResult", "audit_openings", "verify_regulatory_certificate", "CertificateReport", "verify_acceptance", "AcceptanceReport",
}


def _python(*args, **kw):
    """A fresh interpreter on this checkout's package, with every RuntimeWarning raised as an error."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONWARNINGS"}
    env["PYTHONPATH"] = SRC + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return subprocess.run([sys.executable, "-W", "error::RuntimeWarning", *args], capture_output=True, text=True, env=env,
                          timeout=120, **kw)


def test_importing_the_package_loads_none_of_the_command_modules():
    r = _python("-c", "import json, sys, theprotocol.registry; "
                      "print(json.dumps(sorted(m for m in sys.modules if m.startswith('theprotocol.registry.'))))")
    assert r.returncode == 0, r.stderr
    loaded = {m.rsplit(".", 1)[1] for m in json.loads(r.stdout)}
    assert not loaded & set(COMMANDS), sorted(loaded & set(COMMANDS))


@pytest.mark.parametrize("module", COMMANDS)
def test_each_command_runs_without_runpys_warning(module):
    """Without arguments each command answers with its own usage (exit 2); nothing above it."""
    r = _python("-m", f"theprotocol.registry.{module}")
    assert "RuntimeWarning" not in r.stderr and "found in sys.modules" not in r.stderr, r.stderr
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert f"usage: python -m theprotocol.registry.{module}" in r.stdout + r.stderr


def test_the_audit_evidence_command_still_gives_its_verdict_and_nothing_else(tmp_path):
    pytest.importorskip("cryptography")
    golden = json.loads((pathlib.Path(__file__).parent / "fixtures" / "audit_evidence_golden.json").read_text(encoding="utf-8"))
    bundle = registry.make_audit_evidence_bundle(copy.deepcopy(golden["manifest"]), copy.deepcopy(golden["answers"]))
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(bundle), encoding="utf-8")
    r = _python("-m", "theprotocol.registry.audit_evidence", str(p), golden["pubkey_b64"])
    assert (r.returncode, r.stderr) == (0, ""), (r.returncode, r.stderr)
    assert r.stdout.startswith("VALID: grant "), r.stdout


def test_every_exported_name_still_imports_and_is_the_modules_own():
    script = r"""
import json, theprotocol.registry as reg
# the names first, on a fresh package: dir() before any read (a read caches the name), then each lazy one is loaded by the
# reads below, not by an import beforehand
out = {"in_dir": sorted(set(reg.__all__) - set(dir(reg)))}
out["all"] = sorted(reg.__all__)
out["missing"] = [n for n in reg.__all__ if not hasattr(reg, n)]
ns = {}
exec("from theprotocol.registry import *", ns)
out["star"] = sorted(n for n in ns if not n.startswith("__"))
from theprotocol.registry import acceptance, audit_evidence, distribution_report, regulatory_certificate
out["same"] = {
    "verify_audit_evidence": reg.verify_audit_evidence is audit_evidence.verify_bundle,
    "make_audit_evidence_bundle": reg.make_audit_evidence_bundle is audit_evidence.make_bundle,
    "EvidenceResult": reg.EvidenceResult is audit_evidence.EvidenceResult,
    "verify_distribution_envelope": reg.verify_distribution_envelope is distribution_report.verify_distribution_envelope,
    "VerifyResult": reg.VerifyResult is distribution_report.VerifyResult,
    "verify_regulatory_certificate": reg.verify_regulatory_certificate is regulatory_certificate.verify_certificate,
    "CertificateReport": reg.CertificateReport is regulatory_certificate.CertificateReport,
    "verify_acceptance": reg.verify_acceptance is acceptance.verify_acceptance,
    "AcceptanceReport": reg.AcceptanceReport is acceptance.AcceptanceReport,
}
try:
    reg.no_such_name
    out["unknown"] = "no error"
except AttributeError as e:
    out["unknown"] = str(e)
print(json.dumps(out))
"""
    r = _python("-c", script)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert set(out["all"]) == EXPORTED
    assert out["missing"] == [] and out["in_dir"] == []
    assert set(out["star"]) == EXPORTED
    assert all(out["same"].values()), out["same"]
    assert "no_such_name" in out["unknown"]
