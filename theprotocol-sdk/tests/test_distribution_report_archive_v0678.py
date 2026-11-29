"""V0678 78-JA (Guild gwo_a0ddc184e7eacd6d5624fd64): the offline verifier reads the registry's archive of retired keys.

A report signed long ago names a key that has left /.well-known/registry-jwks.json (a retired key stays there 7 days). With the
registry's archive (/.well-known/registry-jwks-archive.json) the verifier asks it ONLY when the JWKS lacks the kid, accepts a key it
publishes as `retired` only for a report whose own signed generated_at lies inside the key's window, and refuses a `revoked` key
whatever the time. The registry's own golden envelope (generated_at 2026-11-16T12:00:00Z, kid ...golden#1) is the record: the
archive entries are what the registry's archive route publishes (agentvault_registry.services.registry_key_archive.archive_entry).
RED before: verify_distribution_envelope took no archive, and every such report was `no_key` for good.
"""
import copy
import json
import pathlib

import pytest

pytest.importorskip("cryptography")

from theprotocol.registry import distribution_report as dr
from theprotocol.registry import verify_distribution_envelope

GOLDEN = json.loads((pathlib.Path(__file__).parent / "fixtures" / "distribution_report_golden.json").read_text())
KID = "spiffe://golden.test/registry/golden#1"


def _golden():
    return copy.deepcopy(GOLDEN["envelope"]), copy.deepcopy(GOLDEN["jwks"])


def _archive(state="retired", start="2026-11-10T00:00:00+00:00", until="2026-11-20T00:00:00+00:00", **extra):
    jwk = dict(copy.deepcopy(GOLDEN["jwks"]["keys"][0]))
    jwk.update({"kid": KID, "alg": "EdDSA", "use": "sig", "state": state, "window": {"from": start, "until": until}, **extra})
    return {"archive_version": 1, "keys": [jwk]}


NO_KEYS = {"keys": []}                                  # the key has left the JWKS


def test_a_report_signed_inside_its_keys_window_verifies_from_the_archive():
    env, _jwks = _golden()
    assert verify_distribution_envelope(env, NO_KEYS).reason == "no_key", "without the archive: as before"
    r = verify_distribution_envelope(env, NO_KEYS, _archive())
    assert r.ok is True and (r.kind, r.subject, r.changes) == ("distribution.release.report", "V0666_golden", 2)


def test_a_report_dated_after_its_key_retired_is_refused():
    env, _jwks = _golden()
    r = verify_distribution_envelope(env, NO_KEYS, _archive(until="2026-11-16T11:59:59+00:00"))
    assert r.ok is False and r.reason == "outside_window"
    r = verify_distribution_envelope(env, NO_KEYS, _archive(start="2026-11-16T12:00:01+00:00", until="2026-11-30T00:00:00+00:00"))
    assert r.ok is False and r.reason == "outside_window", "dated before its key existed"
    assert verify_distribution_envelope(env, NO_KEYS, _archive(until="2026-11-16T12:00:00+00:00")).ok, "the window's end is inside"


def test_a_revoked_key_verifies_nothing_whatever_the_time():
    env, _jwks = _golden()
    r = verify_distribution_envelope(env, NO_KEYS, _archive(state="revoked", revoked_at="2026-11-25T00:00:00+00:00",
                                                            revoked_reason="compromised"))
    assert r.ok is False and r.reason == "revoked"


def test_the_archive_is_asked_only_when_the_jwks_lacks_the_key_and_a_changed_report_still_fails():
    env, jwks = _golden()
    assert verify_distribution_envelope(env, jwks, _archive(state="revoked")).ok, \
        "a key in the JWKS verifies as before: the archive is not asked"
    env["report"]["changes"][0]["title"] = "another title"
    assert verify_distribution_envelope(env, NO_KEYS, _archive()).reason == "digest"
    env2, _ = _golden()
    env2["signature"]["value"] = env2["signature"]["value"][::-1]
    assert verify_distribution_envelope(env2, NO_KEYS, _archive()).reason == "signature"


def test_a_report_without_a_zoned_generated_at_cannot_be_placed_in_a_window():
    env, _ = _golden()
    env["report"]["generated_at"] = "2026-11-16T12:00:00"
    env["digest"] = __import__("hashlib").sha256(json.dumps(env["report"], sort_keys=True, separators=(",", ":"), default=str)
                                                 .encode("utf-8")).hexdigest()
    r = verify_distribution_envelope(env, NO_KEYS, _archive())
    assert r.ok is False and r.reason == "no_signed_time"


def test_the_files_and_the_command_line_take_the_archive(tmp_path, capsys):
    env, _ = _golden()
    doc, keys, arc = tmp_path / "report.json", tmp_path / "jwks.json", tmp_path / "archive.json"
    doc.write_text(json.dumps(env))
    keys.write_text(json.dumps(NO_KEYS))
    arc.write_text(json.dumps(_archive()))
    assert dr.verify_files(str(doc), str(keys)).reason == "no_key"
    assert dr.verify_files(str(doc), str(keys), str(arc)).ok
    assert dr.main([str(doc), str(keys), str(arc)]) == 0 and "VALID" in capsys.readouterr().out
    arc.write_text(json.dumps(_archive(state="revoked")))
    assert dr.main([str(doc), str(keys), str(arc)]) == 1 and "NOT VALID: revoked" in capsys.readouterr().out
