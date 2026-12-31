"""V0674 74-OS: an operator is born with the switches the roll scripts apply, from ONE list.

Until now every switch a V06NN operator roll script applied lived only in that script (GAMES_ENABLED=false, the governance
and commons set, CODE_CHANGES_GOVERNING_REGISTRY=EU, COCKPIT_DESK_ENABLED=true, the BaFin pair ...), so an operator
provisioned after the roll was born without them. `config/operator_switches.json` is the one list:

  * the operator provisioner writes it into a new operator's `.env.operator` (the profile the registry names in
    OPERATOR_SWITCH_PROFILE; unset writes nothing, so the provisioner is byte-inert until a roll sets it);
  * the roll scripts apply the SAME file through `operator_switches.py apply` (a copy of the module and the list read out
    of the image being rolled), so the two cannot differ;
  * `operator_switches.py check <script>` fails a roll script whose `*_env` helper sets a switch the list does not carry;
  * `operator_switches.py compare` reads an operator's env against the list, names only.

The module is standard-library only: a roll script runs it on the host, outside the registry's environment.
"""
from __future__ import annotations

import ast
import copy
import io
import json
import pathlib
import shutil
import stat
import subprocess
import sys

import pytest

import agentvault_registry as _pkg
from agentvault_registry.services import cloud_provisioner as cp
from agentvault_registry.services import operator_switches as osw

SRC = pathlib.Path(_pkg.__file__).resolve().parent
MODULE_FILE = SRC / "services" / "operator_switches.py"
LIST_FILE = pathlib.Path(osw.default_path())

PRODUCTION_SET = {   # what the V0673 production roll's helpers apply (sync_env, bafin_env, member_env, and the V0437 pair it requires)
    "CHAT_FEDERATION_ENABLED": "true", "CONTRACTS_XFRAME_MODE": "enforce", "FEDERATION_SYNC_INTERVAL_SECONDS": "30",
    "STAKING_REWARDS_ENABLED": "false", "AGORA_DISTRIBUTIONS_ENABLED": "false",
    "GOVERNANCE_WEIGHT_MODE": "member", "GOVERNANCE_PRESENCE_MODE": "conditional", "STAKING_ENABLED": "false",
    "FEDERATION_BALLOT_MODE": "on", "COMMONS_ENABLED": "true", "COMMONS_MAX_BUDGET": "100",
    "CAPABILITY_CIRCUIT_BREAKER_ENABLED": "true", "WORKFLOW_TEMPLATES_ENABLED": "true",
    "CODE_CHANGES_GOVERNING_REGISTRY": "EU", "COCKPIT_DESK_ENABLED": "true",
    # V0688 87-FU: the twelve functions the four production operators got with V0687's roll (the trial on the sandbox operators first),
    # now in the list so a new operator is born with them (tests/test_operator_functions_v0688.py names each and its order)
    "CHAT_SESSION_INVITES_ENABLED": "true", "DECLARED_LINKS_ENABLED": "true", "WORK_ITEMS_ENABLED": "true", "AUDIT_GRANTS_MODE": "on",
    "GUILD_ACCEPTANCE_MODE": "on", "TRACK_RECORD_SPLIT_MODE": "on", "TRUST_FOLD_MODE": "on", "GUILD_MINTS_CONTRACTS": "true",
    "ORG_AGENT_COMMISSION_ENABLED": "true", "ORG_WORKFLOWS_ENABLED": "true", "ORG_DOOR_PERMITS_ENABLED": "true", "CHAT_APPROVAL_PLANS": "on",
    # 89-OPX: the eleven words that stand on all four production operators and that no roll list named (three are the ledger service's)
    "OPA_ENFORCE": "true", "FUNDS_HOLD_MODE": "enforce", "TEG_FUNDS_HOLD_MODE": "enforce", "TEG_LEDGER_GATE_MODE": "enforce",
    "CROSS_TEG_PARTNER_RULE_MODE": "enforce", "OWNER_SUSPEND_MODE": "on", "REGULATOR_WRITE_MODE": "enforce",
    "REGULATORY_CERTIFICATES_MODE": "shadow", "PHYSICAL_PROFILES_MODE": "on", "COMPUTE_WORKLOADS_MODE": "on", "MACHINE_PROXY_MODE": "on",
    # 89-TX: an operator takes no projection snapshot (the packages wrote it on until then)
    "ENABLE_PROJECTION_SNAPSHOTS": "false",
    # V0691 91-GL: limit tests on as at the networks (nothing rises without an owner's higher numbers); V0691's roll writes it
    "LIMIT_TESTS_MODE": "on",
}


@pytest.fixture()
def doc():
    return osw.load()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("OPERATOR_SWITCH_PROFILE", "OPERATOR_SWITCHES_FILE"):
        monkeypatch.delenv(k, raising=False)


# ── the list itself ─────────────────────────────────────────────────────────────────────────────────────────────

def test_the_list_is_valid_and_names_its_profiles(doc):
    assert osw.validate(doc) == []
    assert set(doc["profiles"]) == {"production", "sandbox-parity", "sandbox-membership", "own-root"}
    assert all(p["about"].strip() for p in doc["profiles"].values())


def test_production_profile_is_what_the_v0673_roll_applies(doc):
    got = dict(l.split("=", 1) for l in osw.lines_for("production", doc))
    assert got == PRODUCTION_SET, "the production profile must equal what the newest production roll's helpers apply"
    for s in osw.switches_for("production", doc):
        assert s["added"].startswith("V") and s["note"].strip(), s["key"]


def test_each_switch_says_which_release_added_it(doc):
    added = {s["key"]: s["added"] for s in osw.switches_for("production", doc)}
    assert added["COCKPIT_DESK_ENABLED"] == "V0672" and added["CODE_CHANGES_GOVERNING_REGISTRY"] == "V0666"
    assert added["COMMONS_ENABLED"] == "V0652" and added["STAKING_REWARDS_ENABLED"] == "V0520"
    assert added["GOVERNANCE_WEIGHT_MODE"] == "V0564" and added["WORKFLOW_TEMPLATES_ENABLED"] == "V0664"


def test_games_is_retired_not_active(doc):
    """74-GG removed the games: no profile writes the switch, and the list names it so a roll or a check says so."""
    assert "GAMES_ENABLED" not in {k for p in doc["profiles"] for k in osw.owned_keys(p, doc)}
    assert "GAMES_ENABLED" in osw.retired_keys(doc)


def test_sandbox_profiles_follow_the_v0673_sandbox_roll(doc):
    mem = dict(l.split("=", 1) for l in osw.lines_for("sandbox-membership", doc))
    par = dict(l.split("=", 1) for l in osw.lines_for("sandbox-parity", doc))
    assert mem["GOVERNANCE_PRESENCE_MODE"] == "off" and mem["GOVERNANCE_MEMBER_MIN_BOND_AGE_DAYS"] == "0"
    assert par["GOVERNANCE_PRESENCE_MODE"] == "conditional" and par["COMMONS_ENABLED"] == "true" and par["COMMONS_MAX_BUDGET"] == "100"
    for side in (mem, par):   # the local-operator set (agorasim_env, spawn_env, the V0437 pair and CONTRACTS_V2) and the sync cadence
        for k, v in (("EXCHANGE_ENABLED", "true"), ("TREASURY_MM_ENABLED", "true"), ("EXCHANGE_PASSPORT_ENABLED", "true"),
                     ("AGENT_SPAWN_ENABLED", "true"), ("SPAWN_WALLET_ANCHOR_MODE", "on"), ("CHAT_FEDERATION_ENABLED", "true"),
                     ("CONTRACTS_XFRAME_MODE", "enforce"), ("CONTRACTS_V2_ENABLED", "true"), ("FEDERATION_SYNC_INTERVAL_SECONDS", "30"),
                     ("STAKING_ENABLED", "false"), ("GOVERNANCE_WEIGHT_MODE", "member")):
            assert side.get(k) == v, k


def test_lines_are_plain_key_value_in_list_order(doc):
    lines = osw.lines_for("production", doc)
    assert all("=" in l and " " not in l and "#" not in l for l in lines)
    assert [l.split("=")[0] for l in lines] == [s["key"] for s in osw.switches_for("production", doc)]
    assert len(set(l.split("=")[0] for l in lines)) == len(lines), "a key written twice would leave a roll refusing 'set twice'"


def test_derived_keys_are_known_to_the_list_but_never_written_by_it(doc):
    """A switch whose value is read from the node (the operator's own PUBLIC_URL, the parent's trust domain) is named, so a
    roll script may set it, and carries no value, so the list never writes one."""
    assert {"PUBLIC_BASE_URL", "DID_ISSUER_NAMESPACE"} <= osw.derived_keys(doc)
    assert not (osw.derived_keys(doc) & {k for p in doc["profiles"] for k in osw.owned_keys(p, doc)})
    assert osw.derived_keys(doc) <= osw.known_keys(doc)


# ── validation: every refusal has its green twin above ──────────────────────────────────────────────────────────

def _mut(doc, fn):
    d = copy.deepcopy(doc); fn(d); return osw.validate(d)


def test_validation_refuses_a_secret_shaped_name(doc):
    for name in ("API_KEY_SECRET", "ADMIN_PASSWORD", "TEG_ADMIN_API_KEY", "SOME_TOKEN", "PRIVATE_THING", "DB_CREDENTIAL"):
        probs = _mut(doc, lambda d, n=name: d["switches"].append({"key": n, "value": "true", "profiles": ["production"], "added": "V0674", "note": "x"}))
        assert any("secret" in p.lower() for p in probs), name


def test_validation_refuses_a_value_that_is_not_plain(doc):
    for bad in ("two words", "a$b", "a`b", "a\nb", "a#b", "a'b", 'a"b', "a;b", "a=b"):
        probs = _mut(doc, lambda d, b=bad: d["switches"].append({"key": "NEW_THING_ENABLED", "value": b, "profiles": ["production"], "added": "V0674", "note": "x"}))
        assert any("value" in p for p in probs), repr(bad)


def test_validation_refuses_structure_errors(doc):
    ok = {"key": "NEW_THING_ENABLED", "value": "true", "profiles": ["production"], "added": "V0674", "note": "x"}
    assert _mut(doc, lambda d: d["switches"].append(dict(ok))) == [], "the control entry is valid"
    assert any("profile" in p for p in _mut(doc, lambda d: d["switches"].append(dict(ok, profiles=["nonesuch"]))))
    assert any("lowercase" in p or "key" in p for p in _mut(doc, lambda d: d["switches"].append(dict(ok, key="lower_case"))))
    assert any("added" in p for p in _mut(doc, lambda d: d["switches"].append(dict(ok, added="next release"))))
    assert any("note" in p for p in _mut(doc, lambda d: d["switches"].append(dict(ok, note=""))))
    assert any("twice" in p or "duplicate" in p for p in _mut(doc, lambda d: d["switches"].extend([dict(ok), dict(ok)])))
    assert any("retired" in p for p in _mut(doc, lambda d: d["switches"].append(dict(ok, key="GAMES_ENABLED"))))
    assert any("schema" in p for p in _mut(doc, lambda d: d.update(schema=2)))


def test_the_same_key_may_differ_between_profiles_only_when_the_profiles_are_disjoint(doc):
    sw = [s for s in doc["switches"] if s["key"] == "GOVERNANCE_PRESENCE_MODE"]
    assert len(sw) == 3 and {p for s in sw for p in s["profiles"]} == {"production", "sandbox-parity", "sandbox-membership"}
    probs = _mut(doc, lambda d: d["switches"].append({"key": "GOVERNANCE_PRESENCE_MODE", "value": "off", "profiles": ["production"], "added": "V0674", "note": "x"}))
    assert any("twice" in p or "duplicate" in p for p in probs)


# ── the profile and what the provisioner writes ────────────────────────────────────────────────────────────────

def test_named_profile_is_dark_unless_named(monkeypatch):
    assert osw.named_profile() is None
    monkeypatch.setenv("OPERATOR_SWITCH_PROFILE", "   ")
    assert osw.named_profile() is None
    monkeypatch.setenv("OPERATOR_SWITCH_PROFILE", "production")
    assert osw.named_profile() == "production"
    monkeypatch.setenv("OPERATOR_SWITCH_PROFILE", "prodution")
    with pytest.raises(osw.SwitchListError) as e:
        osw.named_profile()
    assert "prodution" in str(e.value) and "production" in str(e.value), "a typo names the profiles that exist"


def _parent(monkeypatch, **extra):
    for k in cp.PARENT_POSTURE_KEYS:
        monkeypatch.delenv(k, raising=False)
    base = {"GOVERNANCE_WEIGHT_MODE": "member", "GOVERNANCE_PRESENCE_MODE": "conditional", "FEDERATION_BALLOT_MODE": "on",
            "COMMONS_ENABLED": "true", "COMMONS_MAX_BUDGET": "100", "CAPABILITY_CIRCUIT_BREAKER_ENABLED": "true",
            "REPUTATION_BOND_MODE": "enforce", "FEDERATION_SYNC_INTERVAL_SECONDS": "120"}
    base.update(extra)
    for k, v in base.items():
        monkeypatch.setenv(k, v)


def test_provisioner_writes_nothing_from_the_list_while_no_profile_is_named(monkeypatch):
    _parent(monkeypatch)
    sink = cp._EnvSink(None)
    inherited, switched = cp._write_operator_posture(sink)
    assert switched == [] and "WORKFLOW_TEMPLATES_ENABLED" not in sink.as_pairs()
    assert "GOVERNANCE_WEIGHT_MODE" in inherited, "with no profile the inheritance is exactly what it was"


def test_dry_run_provision_env_carries_every_production_switch_exactly_once(monkeypatch):
    _parent(monkeypatch)
    monkeypatch.setenv("OPERATOR_SWITCH_PROFILE", "production")
    sink = cp._EnvSink(None)
    sink.write("REGISTRY_NAME=cloud-op-dryrun\n")
    inherited, switched = cp._write_operator_posture(sink)
    text = "".join(sink.lines)
    pairs = sink.as_pairs()
    keys = [l.split("=", 1)[0] for l in text.splitlines() if "=" in l and not l.startswith("#")]
    for k, v in PRODUCTION_SET.items():
        assert pairs[k] == v, k
        assert keys.count(k) == 1, f"{k} must appear once (a roll refuses a key it finds twice)"
    assert "GAMES_ENABLED" not in pairs
    assert set(switched) == set(PRODUCTION_SET)
    assert "REPUTATION_BOND_MODE" in inherited and "GOVERNANCE_WEIGHT_MODE" not in inherited, "a key the list owns is not inherited as well"


def test_the_list_wins_over_the_parent_where_they_differ(monkeypatch):
    _parent(monkeypatch, COMMONS_MAX_BUDGET="7", FEDERATION_SYNC_INTERVAL_SECONDS="120")
    monkeypatch.setenv("OPERATOR_SWITCH_PROFILE", "production")
    sink = cp._EnvSink(None)
    cp._write_operator_posture(sink)
    p = sink.as_pairs()
    assert p["COMMONS_MAX_BUDGET"] == "100" and p["FEDERATION_SYNC_INTERVAL_SECONDS"] == "30"


def test_inherit_skip_is_optional_and_changes_nothing_else(monkeypatch):
    _parent(monkeypatch)
    a, b = io.StringIO(), io.StringIO()
    assert cp._inherit_parent_posture(a) == cp._inherit_parent_posture(b, skip=frozenset()) and a.getvalue() == b.getvalue()


def test_the_provisioner_validates_the_profile_before_it_writes_anything():
    src = (SRC / "services" / "cloud_provisioner.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "provision_cloud_operator")
    body = ast.get_source_segment(src, fn)
    first_check = body.index("operator_switches.named_profile()")
    assert first_check < body.index("allocate_port_block"), "a typo'd profile refuses before a port block, a bundle or a stack dir"
    assert body.count("_write_operator_posture(f)") == 1 and "_inherit_parent_posture(f)" not in body


# ── the roll side: apply to an env file ─────────────────────────────────────────────────────────────────────────

def _env_file(tmp_path, text, mode=0o600):
    p = tmp_path / ".env.operator"; p.write_text(text); p.chmod(mode); return p


def test_apply_appends_what_is_missing_and_is_idempotent(tmp_path, doc):
    p = _env_file(tmp_path, "REGISTRY_NAME=cloud-op-x\nGOVERNANCE_WEIGHT_MODE=member\nFEDERATION_SYNC_INTERVAL_SECONDS=120  # §REPBOND: the fleet value\n")
    inode = p.stat().st_ino
    r = osw.apply_to_env_file(str(p), "production", doc, bak_suffix="v0674-env")
    assert "GOVERNANCE_WEIGHT_MODE" in r.unchanged and "COCKPIT_DESK_ENABLED" in r.added and "FEDERATION_SYNC_INTERVAL_SECONDS" in r.replaced
    pairs = dict(l.split("=", 1) for l in p.read_text().splitlines() if "=" in l and not l.startswith("#"))
    assert {k: pairs[k].split()[0] for k in PRODUCTION_SET} == PRODUCTION_SET
    assert (tmp_path / ".env.operator.bak-pre-v0674-env").read_text().startswith("REGISTRY_NAME=cloud-op-x"), "the bak is the file as found"
    assert p.stat().st_ino == inode and stat.S_IMODE(p.stat().st_mode) == 0o600, "same file, same mode"
    before = p.read_text()
    r2 = osw.apply_to_env_file(str(p), "production", doc, bak_suffix="v0674-env")
    assert r2.added == [] and r2.replaced == [] and p.read_text() == before, "a second apply changes nothing"


def test_apply_replaces_only_the_values_the_list_says_it_supersedes(tmp_path, doc):
    p = _env_file(tmp_path, "FEDERATION_SYNC_INTERVAL_SECONDS=120\n")
    osw.apply_to_env_file(str(p), "production", doc, bak_suffix="x")
    assert "FEDERATION_SYNC_INTERVAL_SECONDS=30" in p.read_text().splitlines()[0]
    q = _env_file(tmp_path, "FEDERATION_SYNC_INTERVAL_SECONDS=45\n")
    with pytest.raises(osw.ApplyRefused) as e:
        osw.apply_to_env_file(str(q), "production", doc, bak_suffix="x")
    assert "FEDERATION_SYNC_INTERVAL_SECONDS" in str(e.value) and "45" not in str(e.value), "a refusal names the key, never the value"
    assert q.read_text() == "FEDERATION_SYNC_INTERVAL_SECONDS=45\n", "a refused apply leaves the file as it found it"


def test_apply_refuses_a_different_value_and_a_key_set_twice(tmp_path, doc):
    for text, key in (("COMMONS_MAX_BUDGET=55\n", "COMMONS_MAX_BUDGET"), ("COMMONS_ENABLED=true\nCOMMONS_ENABLED=true\n", "COMMONS_ENABLED")):
        p = _env_file(tmp_path, text)
        with pytest.raises(osw.ApplyRefused) as e:
            osw.apply_to_env_file(str(p), "production", doc, bak_suffix="x")
        assert key in str(e.value)
        assert p.read_text() == text


def test_apply_leaves_a_retired_switch_in_place_and_says_so(tmp_path, doc):
    p = _env_file(tmp_path, "GAMES_ENABLED=false\n")
    r = osw.apply_to_env_file(str(p), "production", doc, bak_suffix="x")
    assert r.retired_present == ["GAMES_ENABLED"] and "GAMES_ENABLED=false" in p.read_text()


def test_apply_to_an_unknown_profile_is_refused(tmp_path, doc):
    p = _env_file(tmp_path, "A=b\n")
    with pytest.raises(osw.SwitchListError):
        osw.apply_to_env_file(str(p), "nonesuch", doc, bak_suffix="x")
    assert p.read_text() == "A=b\n"


# ── the check: a roll script that sets a switch the list does not carry ─────────────────────────────────────────

MEMBER_HELPER = '''member_env() {  # the V0673 production helper, as it stands
  [ -e "$1.bak" ] || cp -p "$1" "$1.bak"
  n=0; for line in GOVERNANCE_WEIGHT_MODE=member GOVERNANCE_PRESENCE_MODE=conditional STAKING_ENABLED=false FEDERATION_BALLOT_MODE=on COMMONS_ENABLED=true COMMONS_MAX_BUDGET=100 CAPABILITY_CIRCUIT_BREAKER_ENABLED=true WORKFLOW_TEMPLATES_ENABLED=true CODE_CHANGES_GOVERNING_REGISTRY=EU COCKPIT_DESK_ENABLED=true; do k=${line%%=*}
    if Q -q "^$k=" "$1"; then [ "$(Q -c "^$line\\$" "$1")" = 1 ] || exit 2
    else printf '%s\\n' "$line" >> "$1"; n=$((n+1)); fi; done
}
'''
BAFIN_HELPER = '''bafin_env() {
  n=0; for line in STAKING_REWARDS_ENABLED=false AGORA_DISTRIBUTIONS_ENABLED=false; do k=${line%%=*}
    printf '%s\\n' "$line" >> "$1"; done
}
'''
TWOAGENT_HELPER = '''twoagent_env() {
  LINES="CHAT_FEDERATION_ENABLED=true CONTRACTS_XFRAME_MODE=enforce"; [ "$2" = local ] && LINES="$LINES CONTRACTS_V2_ENABLED=true"
  PU=$(docker exec "$C" printenv PUBLIC_URL 2>/dev/null)
  printf '%s\\n' "PUBLIC_BASE_URL=$PU" >> "$1"
}
v0438_env() {
  printf '%s\\n' "DID_ISSUER_NAMESPACE=$TD" >> "$1"
}
sync_env() {
  sed -i -E 's|^FEDERATION_SYNC_INTERVAL_SECONDS=120([[:space:]]+#.*)?$|FEDERATION_SYNC_INTERVAL_SECONDS=30  # x|' "$1"
}
'''


def _check(text, doc):
    return osw.check_script_text(text, doc, name="roll.sh")


def test_check_passes_the_real_helper_shapes(doc):
    assert _check(MEMBER_HELPER + BAFIN_HELPER + TWOAGENT_HELPER, doc) == []


def test_check_reads_all_the_shapes_a_helper_uses(doc):
    bad = {
        "for": MEMBER_HELPER.replace("COCKPIT_DESK_ENABLED=true;", "COCKPIT_DESK_ENABLED=true NEW_THING_ENABLED=true;"),
        "LINES": TWOAGENT_HELPER.replace('"CHAT_FEDERATION_ENABLED=true', '"CHAT_FEDERATION_ENABLED=true NEW_THING_ENABLED=true'),
        "LINES-append": TWOAGENT_HELPER.replace('"$LINES CONTRACTS_V2_ENABLED=true"', '"$LINES NEW_THING_ENABLED=true"'),
        "printf": BAFIN_HELPER.replace('"$line" >> "$1"', '"NEW_THING_ENABLED=true" >> "$1"'),
        "sed": TWOAGENT_HELPER.replace("s|^FEDERATION_SYNC_INTERVAL_SECONDS=120", "s|^NEW_THING_ENABLED=120"),
    }
    for shape, text in bad.items():
        found = _check(text, doc)
        assert [f.key for f in found] == ["NEW_THING_ENABLED"], (shape, found)
        assert found[0].helper.endswith("_env") and found[0].reason == "not in the list"


def test_check_fails_on_a_value_the_list_does_not_carry(doc):
    found = _check(MEMBER_HELPER.replace("COMMONS_MAX_BUDGET=100", "COMMONS_MAX_BUDGET=50"), doc)
    assert [(f.key, f.reason) for f in found] == [("COMMONS_MAX_BUDGET", "value differs from the list")]
    assert found[0].helper == "member_env", "the finding names the helper that sets it"


def test_check_names_a_retired_switch(doc):
    found = _check(MEMBER_HELPER.replace("COCKPIT_DESK_ENABLED=true;", "COCKPIT_DESK_ENABLED=true GAMES_ENABLED=false;"), doc)
    assert [(f.key, f.reason) for f in found] == [("GAMES_ENABLED", "retired in V0674")]


def test_check_passes_a_script_that_applies_the_list_and_ignores_other_functions(doc):
    text = 'member_env() { sw_apply "$1" production v0674-env || exit 2; }\nother() { FOO=bar; n=0; for line in A=b C=d; do :; done; }\n'
    assert _check(text, doc) == [], "only *_env helpers that write the env file are in scope; a lib call carries no tokens"


def test_check_cannot_pass_by_finding_nothing(doc):
    """The control the PART 1 'all() over empty' rule asks for: a script with helpers must yield tokens it checked."""
    r = osw.check_script_text(MEMBER_HELPER, doc, name="roll.sh", report=True)
    assert r.helpers == ["member_env"] and r.tokens_checked == 10 and r.findings == []
    r0 = osw.check_script_text("echo nothing\n", doc, name="x.sh", report=True)
    assert r0.helpers == [] and r0.tokens_checked == 0


# ── compare: an operator's env against the list, names only ─────────────────────────────────────────────────────

def test_compare_reports_names_only(doc):
    secret = "SENTINEL_VALUE_9f3a"
    env = "\n".join(["GOVERNANCE_WEIGHT_MODE=member", "COMMONS_MAX_BUDGET=" + secret, "COMMONS_ENABLED=true", "COMMONS_ENABLED=true",
                     "GAMES_ENABLED=false", "ADMIN_PASSWORD=" + secret, "# a comment", ""])
    r = osw.compare_env_text(env, "production", doc)
    assert "GOVERNANCE_WEIGHT_MODE" in r.same and "COMMONS_MAX_BUDGET" in r.differs and "COMMONS_ENABLED" in r.duplicated
    assert "COCKPIT_DESK_ENABLED" in r.missing and r.retired_present == ["GAMES_ENABLED"]
    assert secret not in r.render() and "ADMIN_PASSWORD" not in r.render(), "names of list keys only, never a value, never another key"


# ── the module is runnable on the host with nothing installed ───────────────────────────────────────────────────

def test_module_is_standard_library_only():
    tree = ast.parse(MODULE_FILE.read_text(encoding="utf-8"))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            mods.add(n.module.split(".")[0])
    assert mods <= set(getattr(sys, "stdlib_module_names", mods)), mods - set(sys.stdlib_module_names)


def test_cli_runs_standalone_from_a_copy(tmp_path):
    shutil.copy(MODULE_FILE, tmp_path / "operator_switches.py"); shutil.copy(LIST_FILE, tmp_path / "operator_switches.json")
    base = [sys.executable, "-I", str(tmp_path / "operator_switches.py"), "--file", str(tmp_path / "operator_switches.json")]
    out = subprocess.run(base + ["lines", "production"], capture_output=True, text=True, cwd=str(tmp_path))
    assert out.returncode == 0 and "COCKPIT_DESK_ENABLED=true" in out.stdout.splitlines()
    script = tmp_path / "roll.sh"; script.write_text(MEMBER_HELPER.replace("COCKPIT_DESK_ENABLED=true;", "COCKPIT_DESK_ENABLED=true NEW_THING_ENABLED=true;"))
    bad = subprocess.run(base + ["check", str(script)], capture_output=True, text=True, cwd=str(tmp_path))
    assert bad.returncode == 1 and "NEW_THING_ENABLED" in bad.stdout and "member_env" in bad.stdout
    script.write_text(MEMBER_HELPER)
    good = subprocess.run(base + ["check", str(script)], capture_output=True, text=True, cwd=str(tmp_path))
    assert good.returncode == 0, good.stdout
    envf = tmp_path / ".env.operator"; envf.write_text("A=b\n")
    ap = subprocess.run(base + ["apply", "production", str(envf), "--bak", "v0674-env"], capture_output=True, text=True, cwd=str(tmp_path))
    assert ap.returncode == 0 and "COCKPIT_DESK_ENABLED" in ap.stdout and "COCKPIT_DESK_ENABLED=true" in envf.read_text()
    envf.write_text("COMMONS_MAX_BUDGET=9\n")
    ref = subprocess.run(base + ["apply", "production", str(envf), "--bak", "v0674-env"], capture_output=True, text=True, cwd=str(tmp_path))
    assert ref.returncode == 2 and "COMMONS_MAX_BUDGET" in ref.stdout + ref.stderr


def test_the_list_file_ships_in_the_image_layout():
    """The Dockerfile copies the package tree, so config/ lands at /app/config beside src/ (core/network_profile reads it the same way)."""
    assert LIST_FILE.name == "operator_switches.json" and LIST_FILE.parent.name == "config"
    assert json.loads(LIST_FILE.read_text())["schema"] == 1
