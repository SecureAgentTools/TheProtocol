"""V0682: three SDK texts say what the code does.

* The shot meter's log is a local file: record() appends each job's entry, hash-linked and synced to disk, when the job
  runs. Nothing in the SDK sends it anywhere; the class said its commitments "are published as the work runs".
* PaymentVerifier reads the registry's answer: valid there (the registry answers false for a token that expired, was
  released or failed), issued for this agent, and at least min_amount when one is set; a valid answer is reused for
  cache_ttl seconds. The class said it checks "not expired", which it never reads itself.
* `tp-proxy verify` checks the manifest with the key the manifest itself carries, so without --key an export re-signed
  with any key holds. The command's help and the Proxy README now say to pin the key.
"""
from __future__ import annotations

from pathlib import Path

from theprotocol.payment.verifier import PaymentVerifier
from theprotocol.proxy import cli
from theprotocol.proxy.quantum.meter import ShotMeter

README = Path(__file__).resolve().parent.parent / "proxy" / "README.md"


def test_the_meter_says_its_log_stays_a_local_file(tmp_path):
    doc = " ".join((ShotMeter.__doc__ or "").split())
    assert "published" not in doc and "local file" in doc and "sends" in doc
    m = ShotMeter(dir=str(tmp_path), agent_did="did:theprotocol:test:meter")
    e = m.record("job-1", shots=100)
    assert m.path.parent == tmp_path and e.hash in m.path.read_text(encoding="utf-8")


def test_the_verifier_says_what_it_checks():
    doc = " ".join((PaymentVerifier.__doc__ or "").split())
    assert "not expired" not in doc
    for said in ("min_amount", "issued for this agent", "cache_ttl"):
        assert said in doc, said


def test_the_verify_command_and_the_readme_say_to_pin_the_key():
    [line] = [ln for ln in (cli.__doc__ or "").splitlines() if "tp-proxy verify DIR" in ln]
    help_text = " ".join((cli.__doc__ or "").split())
    assert "without it, any key that signed the manifest holds" in help_text, line
    readme = " ".join(README.read_text(encoding="utf-8").split())
    assert "Without `--key`" in readme and "any key" in readme
