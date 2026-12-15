"""V0685 85-MD: the switch scan, strict, reads zero on the real tree.

scripts/switch_scan.py --strict lists every name the registry and the TEG read that no switch manifest declares (and every
name declared that no code reads). V0682's test only printed that drift; thirteen names had grown under it (the partner
binding and treaty settings, the trust view's refresh, the FX partner lists, the gate's prompt cap, the learned toolsets
switch). This test fails on any new drift. It holds ten of the thirteen, the registry's, to a description read from their
code (a type, a note, the default their reader uses where it has one), and the TEG's three to their place in the config
list, with their defaults read from the TEG's code by the scan.

Red on 94ea0b5d6: the strict scan names the thirteen.
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

from agentvault_registry.services import switch_manifest as sm

HERE = pathlib.Path(__file__).resolve()
SCAN_FILE = HERE.parents[1] / "scripts" / "switch_scan.py"

# name -> (type, default as the code reads it when the name is unset; None: it is computed, not a literal)
THE_TEN = {
    "FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS": ("number", None),
    "FX_PARTNER_TEGS": ("text", None),
    "LIABILITY_GATE_PROMPTS_PER_HOUR": ("number", "10"),
    "MCP_LEARNED_TOOLSETS": ("mode", "on"),
    "PARTNER_BINDING_APPROVE_WAIT_SECONDS": ("number", "15"),
    "PARTNER_BINDING_FINALIZE_WAIT_SECONDS": ("number", "8"),
    "PARTNER_BINDING_READ_SECONDS": ("number", "2"),
    "PARTNER_TREATY_SETTLE_SECONDS": ("number", "600"),
    "SVID_VIEW_REFRESH_SECONDS": ("number", "60"),
    "TRUST_VIEW_APPROVE_WAIT_SECONDS": ("number", "10"),
}
# The TEG's three: a typed entry of the manifest is a switch the TEG itself states to the registry (the eight that
# tests/test_teg_settings_v0683.py pins), so a TEG's plain setting is declared in `config`, as the other TEG_ numbers are.
# name -> the default its reader uses when the name is unset (None: a list, empty when unset).
THE_TEG_THREE = {
    "TEG_FX_PARTNERS": None,
    "TEG_PARTNER_HOLD_READ_SECONDS": "2",
    "TEG_PARTNER_LIST_MAX_AGE_SECONDS": "180",
}


@pytest.fixture(scope="module")
def ss():
    spec = importlib.util.spec_from_file_location("switch_scan_v0685md", SCAN_FILE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def m():
    return sm.read()


@pytest.fixture(scope="module")
def code(ss):
    names, dyn = ss.code_names()
    return names, dyn, ss.teg_src() is not None


def test_the_strict_scan_reads_zero_drift_on_the_real_tree(code, m, ss, capsys):
    names, dyn, teg_scanned = code
    assert len(names) > 1000, f"the scan found {len(names)} names: the walk read nothing like the tree"
    drift = ss.compare(names, m, teg_scanned)
    assert drift["undeclared"] == [], (
        "names the code reads that config/switches.json does not declare (python3 scripts/switch_scan.py --backfill "
        f"declares them; then describe each by hand): {drift['undeclared']}")
    assert drift["read_nowhere"] == [], (
        f"names the manifest declares that no code reads (take the entry out, or mark it retired): {drift['read_nowhere']}")
    capsys.readouterr()
    assert ss.main(["--strict"]) == 0, "the strict scan fails on the real tree"


def test_the_strict_scan_fails_on_a_name_the_manifest_lacks(code, m, ss, monkeypatch, tmp_path):
    """The control: take one of the thirteen out of a copy of the manifest and the strict scan must fail naming it."""
    import json
    names, _dyn, teg_scanned = code
    cases = [("PARTNER_TREATY_SETTLE_SECONDS", "switches")]
    if teg_scanned:
        cases.append(("TEG_PARTNER_LIST_MAX_AGE_SECONDS", "config"))
    for n, where in cases:
        doc = json.loads(json.dumps(m))
        if where == "switches":
            doc["switches"] = [s for s in doc["switches"] if s["name"] != n]
        else:
            doc["config"] = [c for c in doc["config"] if c != n]
        copy = tmp_path / f"switches_{n}.json"
        copy.write_text(json.dumps(doc))
        monkeypatch.setattr(ss, "MANIFEST", str(copy))
        assert ss.main(["--strict"]) == 1, n
        assert ss.compare(names, doc, teg_scanned)["undeclared"] == [n]


def test_each_of_the_ten_registry_names_is_described_from_its_code(code, m):
    names, _dyn, _teg_scanned = code
    by = {s["name"]: s for s in m["switches"]}
    for n, (kind, default) in THE_TEN.items():
        assert n in by, f"{n} is not declared as a switch entry"
        e = by[n]
        assert not e.get("backfilled"), f"{n} is still a backfilled entry nobody described"
        assert e["component"] == "registry", f"{n} is read by the registry"
        assert e["type"] == kind, f"{n} is a {kind}"
        assert len(str(e.get("note") or "").strip()) >= 40, f"{n} has no note saying what it does"
        if default is None:
            assert "default" not in e, f"{n} has no literal default in its code: the note says what unset means"
        else:
            assert e.get("default") == default, f"{n}: the code's default is {default}"
        literal = {d for d in (str(x).strip("'\"") for x in names[n]["defaults"]) if d and not d.startswith("str(")}
        if literal:
            assert literal == {default}, f"{n}: the scan reads the default {sorted(literal)}, the manifest says {default}"


def test_the_tegs_three_are_declared_as_plain_settings_and_read_as_the_code_reads_them(code, m):
    names, _dyn, teg_scanned = code
    declared_switches = {s["name"] for s in m["switches"]}
    for n, default in THE_TEG_THREE.items():
        assert n in m["config"], f"{n} is not declared in the config list"
        assert n not in declared_switches, f"{n} is declared twice"
        if teg_scanned:
            assert names[n]["component"] == "teg", f"{n} is read by the TEG"
            literal = {d for d in (str(x).strip("'\"") for x in names[n]["defaults"]) if d}
            assert literal == ({default} if default is not None else set()), f"{n}: the code's default is {default}"
    typed_teg = {s["name"] for s in m["switches"] if s.get("component") == "teg" and s.get("type")}
    assert not typed_teg & set(THE_TEG_THREE), "a typed TEG entry is one the TEG states: these three are not"


def test_the_one_switch_among_them_takes_its_words_as_the_code_does(m):
    """MCP_LEARNED_TOOLSETS reads off only for the word off (any case, trimmed); every other word, an empty one too, reads on."""
    e = next(s for s in m["switches"] if s["name"] == "MCP_LEARNED_TOOLSETS")
    assert e["values"] == ["on", "off"] and e["other"] == "on" and e["default"] == "on"
    from agentvault_registry.mcp import learned_toolsets as lt
    import os
    saved = os.environ.get("MCP_LEARNED_TOOLSETS")
    try:
        for word, reads in (("off", False), (" OFF ", False), ("on", True), ("0", True), ("false", True), ("", True)):
            os.environ["MCP_LEARNED_TOOLSETS"] = word
            assert lt.enabled() is reads, f"{word!r} reads {'on' if reads else 'off'}"
        os.environ.pop("MCP_LEARNED_TOOLSETS")
        assert lt.enabled() is True
    finally:
        if saved is None:
            os.environ.pop("MCP_LEARNED_TOOLSETS", None)
        else:
            os.environ["MCP_LEARNED_TOOLSETS"] = saved


def test_the_numbers_keep_the_defaults_their_readers_use(m, monkeypatch):
    """The manifest's default for each registry number is the value its reader returns when the name is unset."""
    import os
    from agentvault_registry.core import mtls_auth
    from agentvault_registry.identity.svid_client import SVIDClient
    from agentvault_registry.routers import frame_invitations
    from agentvault_registry.services import liability, partner_treaty
    by = sm.by_name(m)
    for n in ("PARTNER_BINDING_READ_SECONDS", "SVID_VIEW_REFRESH_SECONDS", "PARTNER_TREATY_SETTLE_SECONDS",
              "LIABILITY_GATE_PROMPTS_PER_HOUR", "FEDERATION_SYNC_INTERVAL_SECONDS", "FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS"):
        monkeypatch.delenv(n, raising=False)
    assert float(by["PARTNER_BINDING_READ_SECONDS"]["default"]) == mtls_auth.binding_read_seconds()
    assert int(by["SVID_VIEW_REFRESH_SECONDS"]["default"]) == SVIDClient.view_refresh_seconds()
    assert int(by["PARTNER_TREATY_SETTLE_SECONDS"]["default"]) == partner_treaty.settle_seconds()
    assert int(by["LIABILITY_GATE_PROMPTS_PER_HOUR"]["default"]) == liability._prompts_per_hour()
    # no literal default: three of the 600 s sync interval that is its own default
    assert "default" not in by["FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS"]
    assert mtls_auth.partner_verdict_max_age_seconds() == 1800.0
    # the three waits are read once at import, from the process's env: the manifest says what an unset name reads
    for n, const in (("PARTNER_BINDING_APPROVE_WAIT_SECONDS", "APPROVE_BINDING_WAIT_SECONDS"),
                     ("PARTNER_BINDING_FINALIZE_WAIT_SECONDS", "FINALIZE_BINDING_WAIT_SECONDS"),
                     ("TRUST_VIEW_APPROVE_WAIT_SECONDS", "APPROVE_VIEW_WAIT_SECONDS")):
        if n in os.environ:
            continue                    # this process was started with it set: the constant is that value
        assert float(by[n]["default"]) == getattr(frame_invitations, const), n
