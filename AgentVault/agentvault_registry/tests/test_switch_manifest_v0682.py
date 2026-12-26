"""V0682 82-ST: the switch manifest (config/switches.json) against the code that reads the environment.

Every environment name the registry and the TEG read is declared there once: a switch (how its reader takes the value,
what it needs to work, whether only the env file changes it) or a plain setting. scripts/switch_scan.py finds the names
by AST. The comparison of the two is REPORT-ONLY in this release: the drift both ways is printed into the suite's output
and fails nothing; its strict mode (switch_scan.py --strict), which fails on any drift, is proven here on a planted tree,
one planted name per read shape. What fails here: the manifest's own shape; the population the scan must reach; the
manifest against the three lists that already name switches (the env catalog, the operator switch list, the posture keys
/public/registry-config states); the env-only list; and each database switch naming a table and column that exist (the
database rows that already act as switches; nothing moves into the database).
Red on 07f959d32: no manifest, no scanner, no services/switch_manifest.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import pathlib
import re
import sys

import pytest

from agentvault_registry.database import Base
from agentvault_registry import models  # noqa: F401  (registers every table on Base.metadata)
from agentvault_registry.services import env_catalog as ec
from agentvault_registry.services import registry_card_posture as posture
from agentvault_registry.services import switch_manifest as sm
from agentvault_registry.services import switch_tree, treaty_acts

HERE = pathlib.Path(__file__).resolve()
SCAN_FILE = HERE.parents[1] / "scripts" / "switch_scan.py"
MANIFEST_MODULE = pathlib.Path(sm.__file__)

# The switches only an env file changes: read-only mode; the policy engine; the switches that create or route money; the
# mTLS and licence modes; the two that move together; approval plans; the safety gates' own modes (the funds hold's
# land with 82-FH); the registry's stated environment and regulator role; the assistant bridge's owner; the internal
# sandbox addresses; the tester's test genesis; audit grants; the approval cards' presence floor; what a treaty with another
# network lets agents do (V0687 87-EV).
ENV_ONLY = frozenset({
    "READONLY_MODE", "OPA_ENABLED", "OPA_ENFORCE",
    "TEG_TESTING_FAUCET_ENABLED", "TEG_ONBOARDING_MINT_ENABLED", "MINT_PROXY_SECRET", "MINTING_AUTHORITY",
    "TREASURY_MINT_ON_DEMAND_ENABLED",
    "EVENTSTORE_MTLS_REQUIRED", "TEG_MTLS_REQUIRED", "FEDERATION_LICENCE_MODE", "TEG_FEDERATION_LICENCE_MODE",
    "AGENT_RBAC_MODE", "AGENT_DELEGATION_MODE", "CHAT_APPROVAL_PLANS",
    "TEG_LEDGER_GATE_MODE", "CROSS_TEG_PARTNER_RULE_MODE", "FUNDS_HOLD_MODE", "TEG_FUNDS_HOLD_MODE", "FUNDS_HOLD_PRESENCE",
    "REGISTRY_ENVIRONMENT", "REGULATOR_ROLE_ENABLED", "REGULATOR_CLAIM_SIGNING_ENABLED", "COMMANDER_AI_BRIDGE_OWNER_ID",
    "SANDBOX_A_INTERNAL_URL", "SANDBOX_B_INTERNAL_URL", "SANDBOX_ES_INTERNAL_URL", "MCP_TESTER_TEST_GENESIS",
    "AUDIT_GRANTS_MODE", "CHAT_APPROVAL_PRESENCE",
    "TREATY_A2A_MODE", "TREATY_AUDIT_GRANTS_MODE", "TREATY_CONTRACTS_MODE", "TREATY_GUILD_MODE",
})
EDGE_RULE = re.compile(r"(_MTLS_REQUIRED|_LICEN[CS]E_MODE)$")    # every such switch is env-only, whatever its name


def _scanner():
    spec = importlib.util.spec_from_file_location("switch_scan_v0682", SCAN_FILE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ss():
    return _scanner()


@pytest.fixture(scope="module")
def m():
    return sm.read()


@pytest.fixture(scope="module")
def code(ss):
    names, dyn = ss.code_names()
    return names, dyn, ss.teg_src() is not None


# ── the manifest's own shape ──────────────────────────────────────────────────────────────────────────────────────

def test_the_manifest_is_valid(m):
    assert sm.validate(m) == []
    switches = [s for s in m["switches"] if not s["name"].startswith("db:")]
    assert len(switches) > 300 and len(m["config"]) > 800, "the manifest declares far fewer names than the code reads"


def test_the_validator_refuses_each_kind_of_wrong_entry(m):
    base = json.loads(json.dumps(m))

    def problems(mutate):
        doc = json.loads(json.dumps(base))
        mutate(doc)
        return sm.validate(doc)

    by = lambda doc, n: next(s for s in doc["switches"] if s["name"] == n)  # noqa: E731
    assert any("declared twice" in p for p in problems(lambda d: d["switches"].append(dict(by(d, "OPA_ENABLED")))))
    assert any("config" in p for p in problems(lambda d: d["config"].append("OPA_ENABLED")))
    assert any("env_only without a reason" in p for p in problems(lambda d: by(d, "OPA_ENABLED").pop("env_only_reason")))
    assert any("names no parser" in p for p in problems(lambda d: by(d, "OPA_ENABLED").update(parser="nope")))
    assert any("not one of its values" in p for p in problems(lambda d: by(d, "VOICE_INPUT_MODE").update(other="loud")))
    assert any("probe" in p for p in problems(lambda d: by(d, "VOICE_INPUT_MODE")["depends_on_when"].update(
        device=["probe:nope"])))
    assert any("does not declare" in p for p in problems(lambda d: by(d, "GATEWAY_KEEPER_ENABLED")["depends_on"].append(
        "NOT_A_DECLARED_NAME=on")))
    assert any("zero_means" in p for p in problems(lambda d: by(d, "OPA_ENABLED").update(zero_means="off")))
    assert any("unknown field" in p for p in problems(lambda d: by(d, "OPA_ENABLED").update(colour="red")))
    assert any("cannot be env-only" in p for p in problems(lambda d: by(d, "db:peer_registries.auto_slash_enabled").update(
        env_only=True, env_only_reason="x")))


def test_the_modules_are_standard_library_only():
    for f in (SCAN_FILE, MANIFEST_MODULE):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        mods = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                mods |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                mods.add(n.module.split(".")[0])
        assert mods <= set(sys.stdlib_module_names), (f.name, mods - set(sys.stdlib_module_names))


# ── the scan reaches the trees, and the drift is reported (report-only in this release) ───────────────────────────

def test_the_scan_reads_the_trees_and_reports_the_drift(code, m, ss, capsys):
    names, dyn, teg_scanned = code
    registry = [n for n, e in names.items() if e["component"] in ("registry", "both")]
    assert len(registry) > 1000, f"the scan found {len(registry)} names the registry reads: the walk read nothing like the tree"
    assert "VOICE_INPUT_MODE" in names and "GATEWAY_KEEPER_ENABLED" in names and "AUDIT_GRANTS_MODE" in names
    drift = ss.compare(names, m, teg_scanned)
    with capsys.disabled():       # the suite runs with warnings off: the report goes straight into its output
        print("\n[switch manifest, report only]\n" + ss.report(names, dyn, drift, teg_scanned))
    if not teg_scanned:
        pytest.skip("the TEG's source is not mounted here (CI: /agentvault_teg_layer_mvp/src): its names NOT MEASURED")
    teg = [n for n, e in names.items() if e["component"] in ("teg", "both")]
    assert len(teg) > 50, f"the scan found {len(teg)} names the TEG reads"
    assert "TEG_LEDGER_GATE_MODE" in names and names["TEG_LEDGER_GATE_MODE"]["component"] == "teg"


PLANTED = '''
import os
import os as _o
from os import environ, getenv
from agentvault_registry.core.network_profile import knob as _k, bool_knob
from pydantic_settings import BaseSettings
from pydantic import Field

NAME = "PLANT_CONSTANT_ENABLED"
NAMES = ("PLANT_LOOP_A_ENABLED", "PLANT_LOOP_B_ENABLED")
TABLE = {"a": "PLANT_TABLE_A_MODE", "b": "PLANT_TABLE_B_MODE"}
ROWS: dict = {1: "PLANT_ROW_ENABLED"}
LABELS = {"a": "PLANT_NOT_READ_MODE"}


class PlantSettings(BaseSettings):
    PLANT_SETTINGS_ENABLED: bool = False
    plant_field: str = Field("off", validation_alias="PLANT_ALIAS_FIELD_MODE")


def _plant_switch(name, default="false"):
    return (os.getenv(name, default) or default).strip().lower() in ("1", "true")


def plant(env=None):
    a = os.getenv("PLANT_GETENV_ENABLED", "false")
    b = os.environ.get("PLANT_ENVIRON_GET_MODE", "off")
    c = os.environ["PLANT_SUBSCRIPT_ENABLED"]
    d = "PLANT_IN_ENABLED" in os.environ
    e = _k("PLANT_KNOB_MODE", "off")
    f = bool_knob("PLANT_BOOL_KNOB_ENABLED", False)
    g = _o.getenv("PLANT_ALIASED_OS_ENABLED")
    h = getenv("PLANT_BARE_GETENV_ENABLED")
    i = environ.get("PLANT_BARE_ENVIRON_ENABLED")
    j = _plant_switch("PLANT_HELPER_ENABLED")
    k = os.getenv(NAME)
    for n in NAMES:
        os.getenv(n)
    m = (env if env is not None else os.environ).get("PLANT_EXPRESSION_MODE")
    o = os.environ.setdefault("PLANT_SETDEFAULT_ENABLED", "false")
    return a, b, c, d, e, f, g, h, i, j, k, m, o


def plant_table(act):
    name = TABLE.get(act)
    label = LABELS[act]
    p = os.getenv(name) if name else label
    name = act.upper()
    return p, os.environ.get(ROWS[1]), os.getenv(name)
'''
PLANTED_NAMES = {
    "PLANT_CONSTANT_ENABLED", "PLANT_LOOP_A_ENABLED", "PLANT_LOOP_B_ENABLED", "PLANT_SETTINGS_ENABLED",
    "PLANT_ALIAS_FIELD_MODE", "PLANT_GETENV_ENABLED", "PLANT_ENVIRON_GET_MODE", "PLANT_SUBSCRIPT_ENABLED",
    "PLANT_IN_ENABLED", "PLANT_KNOB_MODE", "PLANT_BOOL_KNOB_ENABLED", "PLANT_ALIASED_OS_ENABLED",
    "PLANT_BARE_GETENV_ENABLED", "PLANT_BARE_ENVIRON_ENABLED", "PLANT_HELPER_ENABLED", "PLANT_EXPRESSION_MODE",
    "PLANT_SETDEFAULT_ENABLED", "PLANT_TABLE_A_MODE", "PLANT_TABLE_B_MODE", "PLANT_ROW_ENABLED",
}


@pytest.fixture()
def planted(tmp_path, ss, monkeypatch):
    """A registry tree of one module that reads one planted switch in each shape the scan must see, and a manifest
    that declares none of them."""
    src = tmp_path / "src" / "agentvault_registry"
    (src / "services").mkdir(parents=True)
    (src / "services" / "plant.py").write_text(PLANTED, encoding="utf-8")
    manifest = tmp_path / "switches.json"
    manifest.write_text(json.dumps({"schema": 1, "parsers": {}, "switches": [], "config": ["UNRELATED_SETTING"]}),
                        encoding="utf-8")
    monkeypatch.setattr(ss, "REGISTRY_SRC", str(src))
    monkeypatch.setattr(ss, "MANIFEST", str(manifest))
    monkeypatch.setattr(ss, "teg_src", lambda: None)
    return manifest


def test_the_scan_sees_each_read_shape(planted, ss):
    names, dyn = ss.code_names()
    assert PLANTED_NAMES <= set(names), sorted(PLANTED_NAMES - set(names))
    assert set(names) - PLANTED_NAMES <= {"PLANT_FIELD"}, "a planted read was counted as something it is not"
    assert len(dyn) == 1 and dyn[0].endswith(" name"), "a name given anew is no longer the table's row"


def test_report_only_reports_and_strict_fails_on_a_planted_switch(planted, ss, capsys):
    assert ss.main([]) == 0, "the report-only check must not fail on drift"
    out = capsys.readouterr().out
    for n in PLANTED_NAMES:
        assert n in out, f"the report does not name the undeclared {n}"
    assert "UNRELATED_SETTING" in out.split("read nowhere")[1], "a declared name nothing reads is reported too"
    assert ss.main(["--strict"]) == 1, "the strict check must fail on drift"


def test_backfill_declares_every_planted_name_and_strict_then_passes(planted, ss, capsys):
    doc = json.loads(planted.read_text())
    doc["config"] = []
    doc["switches"] = [{"name": "PLANT_GETENV_ENABLED", "component": "registry", "type": "bool", "parser": "any_true",
                        "note": "a hand-written entry", "env_only": True, "env_only_reason": "kept as written"}]
    planted.write_text(json.dumps(doc))
    added_switches, added_config, _ = ss.backfill(str(planted))
    after = json.loads(planted.read_text())
    declared = {s["name"] for s in after["switches"]} | set(after["config"])
    assert PLANTED_NAMES <= declared
    hand = next(s for s in after["switches"] if s["name"] == "PLANT_GETENV_ENABLED")
    assert hand["note"] == "a hand-written entry" and hand["env_only"] is True and "backfilled" not in hand
    new = next(s for s in after["switches"] if s["name"] == "PLANT_ENVIRON_GET_MODE")
    assert new["backfilled"] is True and new["default"] == "off"
    assert added_switches + added_config == len(declared) - 1      # all but the hand-written one
    capsys.readouterr()
    assert ss.main(["--strict"]) == 0


# ── the manifest against the lists that already name switches ───────────────────────────────────────────────────

def test_the_manifest_carries_the_env_catalog_and_the_operator_list(m, ss):
    by = sm.by_name(m)
    derived = ss.derived_fields()
    assert len(derived) > 30
    wrong = []
    for name, fields in sorted(derived.items()):
        entry = by.get(name)
        if entry is None:
            wrong.append(f"{name}: named by a list, not declared as a switch")
            continue
        for k, v in fields.items():
            if entry.get(k) != v:
                wrong.append(f"{name}.{k}: {entry.get(k)!r}, the list says {v!r}")
    assert not wrong, "run python3 scripts/switch_scan.py --backfill:\n" + "\n".join(wrong)
    for e in ec.CATALOG:
        assert by[e.primary].get("catalog_key") == e.key


def test_every_posture_key_names_one_switch(m):
    stated = {}
    for s in m["switches"]:
        if s.get("posture_key"):
            assert s["posture_key"] not in stated, f"two switches claim posture key {s['posture_key']}"
            stated[s["posture_key"]] = s["name"]
    keys = set(posture.POSTURE_KEYS) | set(posture.REGULATION_POSTURE_KEYS)
    assert set(stated) == keys, (sorted(keys - set(stated)), sorted(set(stated) - keys))


def test_the_env_only_list(m):
    by = sm.by_name(m)
    env_only = {n for n, s in by.items() if s.get("env_only")}
    assert ENV_ONLY <= env_only, sorted(ENV_ONLY - env_only)
    edge = {n for n in by if EDGE_RULE.search(n)}
    assert edge and edge <= env_only, sorted(edge - env_only)
    for n in env_only:
        assert by[n].get("env_only_reason"), n


def test_the_acts_under_a_treaty_are_named_as_their_reader_takes_them(m):
    """V0687 87-EV: one switch per act that a treaty with another network can open (services/treaty_acts). V0688 87-TC: contracts are one of
    them now, and need the cross-frame contracts of one network (CONTRACTS_XFRAME_MODE) to be enforced."""
    by, acts = sm.by_name(m), treaty_acts
    named = {act for act, name in acts.SWITCH_ENV.items() if name in by}
    assert named == set(acts.ACTS) and acts.SWITCH_ENV[acts.CONTRACTS] not in m["config"]
    for act in named:
        entry = by[acts.SWITCH_ENV[act]]
        assert (entry["type"], tuple(entry["values"]), entry["other"], entry["default"]) == ("mode", acts.MODES, acts.OFF, acts.OFF)
        for word, state in ((None, "OFF"), ("off", "OFF"), ("closing", "ON"), ("On", "ON"), ("enforce", "OFF")):
            said, shown, warnings = switch_tree.interpret(entry, word, "default" if word is None else "set", m["parsers"])
            assert said == state and shown in acts.MODES and bool(warnings) == (word == "enforce"), (act, word)
    assert (by["TREATY_GUILD_MODE"]["depends_on"], by["TREATY_AUDIT_GRANTS_MODE"]["depends_on"]) == (["GUILD_ENABLED=on"], ["AUDIT_GRANTS_MODE=on"])
    assert by["TREATY_CONTRACTS_MODE"]["depends_on"] == ["CONTRACTS_XFRAME_MODE=enforce"]


def test_the_database_switches_name_columns_that_exist(m):
    tables = Base.metadata.tables
    rows = [s["name"] for s in m["switches"] if s["name"].startswith("db:")]
    assert len(rows) >= 10
    for n in rows:
        g = sm.DB_NAME.match(n)
        assert g, n
        t = tables.get(g.group("table"))
        assert t is not None, f"{n}: no table {g.group('table')}"
        if g.group("column"):
            assert g.group("column") in t.c, f"{n}: table {t.name} has no column {g.group('column')}"
        else:
            assert {"key", "value"} <= set(t.c.keys()), f"{n}: {t.name} is not a key/value table"


def test_the_worked_examples_are_described(m):
    by = sm.by_name(m)
    keeper = by["GATEWAY_KEEPER_ENABLED"]
    assert keeper["tree"] == "gateway_keeper" and set(keeper["depends_on"]) == {
        "EXCHANGE_PASSPORT_ENABLED=on", "TEG_API_BASE_URL=set", "db:gateway_float_keeper_config.enabled=on",
        "db:gateway_float_keeper_config.operator_mode=worker"}
    voice = by["VOICE_INPUT_MODE"]
    assert voice["tree"] == "voice" and voice["depends_on_when"] == {
        "device": ["probe:speech_pack"], "device+frame": ["probe:speech_pack", "probe:speech_socket"]}
    grants = by["AUDIT_GRANTS_MODE"]
    assert grants["tree"] == "audit_grants" and grants["depends_on_when"] == {"on": ["probe:opa_audit_policy"]}
    assert by["db:gateway_float_keeper_config.max_move_per_cycle"]["zero_means"] == "unlimited"
    assert by["db:peer_registries.auto_slash_max_avt"]["zero_means"] == "off"
