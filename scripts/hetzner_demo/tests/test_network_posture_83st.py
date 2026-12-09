"""V0683 83-ST item 3: a production frame the network runs is born with the network's production posture, and a host check names any that is not.

EU and ASIA run staking, staking rewards and AGORA distributions off, the governance weight by membership, and the TEG's ledger gate and partner rule on
enforce. Rosa and Nila, born from the same template, read none of it until 2026-12-06 (the staking trio) and the rest at the V0683 roll: nothing in the
standup wrote it. Now:
  * standup_driver.NETWORK_POSTURE is the whole list, network_posture_applies says for whom (a production frame, and not the kit's standup, which passes
    the operator's accepted terms), network_posture_lines are written into the rendered env (mutate_rendered), --no-network-posture leaves them out;
  * the four registry names are bare names the compose maps nowhere (a mapped one would shadow the env file: row 144's class), and the two TEG gates are
    the FT_ carriers the compose maps onto the TEG;
  * network_posture_check reads the RUNNING containers' effective values, never an env file's, and names a production frame that differs.
RED on origin (f11cbb96): no NETWORK_POSTURE, no network_posture_lines, no --no-network-posture, no network_posture_check.py."""
import importlib.util
import json
import pathlib
import re

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


drv = _load("standup_driver_83st", HERE.parent / "standup_driver.py")
chk = _load("network_posture_check_83st", HERE.parent / "network_posture_check.py")
ENV = (ROOT / "templates" / "frame-test" / "frame-test.env.tmpl").read_text(encoding="utf-8")
TPL = (ROOT / "templates" / "frame-test" / "docker-compose.frame-test.yml.tmpl").read_text(encoding="utf-8")
DRIVER = (HERE.parent / "standup_driver.py").read_text(encoding="utf-8")


class A:
    def __init__(self, **kw):
        self.__dict__.update(kw)


SIX = [("STAKING_ENABLED", "false"), ("STAKING_REWARDS_ENABLED", "false"), ("AGORA_DISTRIBUTIONS_ENABLED", "false"),
       ("GOVERNANCE_WEIGHT_MODE", "member"), ("FT_TEG_TEG_LEDGER_GATE_MODE", "enforce"), ("FT_TEG_CROSS_TEG_PARTNER_RULE_MODE", "enforce")]


# ── the list and for whom ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_posture_is_exactly_these_six():
    assert [(k, v) for k, v, _w, _n in drv.NETWORK_POSTURE] == SIX
    assert [(w, n) for _k, _v, w, n in drv.NETWORK_POSTURE] == [
        ("registry", "STAKING_ENABLED"), ("registry", "STAKING_REWARDS_ENABLED"), ("registry", "AGORA_DISTRIBUTIONS_ENABLED"),
        ("registry", "GOVERNANCE_WEIGHT_MODE"), ("teg", "TEG_LEDGER_GATE_MODE"), ("teg", "CROSS_TEG_PARTNER_RULE_MODE")]


def test_the_certificate_mode_is_not_a_birth_switch():
    # its word describes the certified side: shadow on a frame regulators certify, off on a regulator (the read of 2026-12-06)
    assert "REGULATORY_CERTIFICATES_MODE" not in {k for k, *_ in drv.NETWORK_POSTURE}


def test_a_network_production_frame_gets_the_lines():
    assert drv.network_posture_lines(A(posture="production")) == SIX


def test_a_sandbox_frame_gets_none():
    assert drv.network_posture_lines(A(posture="sandbox")) == []
    assert drv.network_posture_lines(A()) == []                                   # no posture stated reads as none


def test_the_kits_standup_gets_none():
    # frame-up passes the operator's accepted terms; its operator chooses its own staking and governance
    assert drv.network_posture_lines(A(posture="production", admin_accepted="1.4")) == []
    assert drv.network_posture_lines(A(posture="production", admin_accepted="  ")) == SIX   # blank is not accepted terms


def test_the_opt_out_leaves_them_out():
    assert drv.network_posture_lines(A(posture="production", no_network_posture=True)) == []
    assert drv.network_posture_lines(A(posture="production", no_network_posture=False)) == SIX


# ── the standup writes them, and the compose reads them ────────────────────────────────────────────────────────────────────────────────────────
def test_the_standup_applies_them_to_the_rendered_env():
    fn = DRIVER[DRIVER.index("def mutate_rendered("):]
    fn = fn[:fn.index("\ndef ", 1)]
    assert re.search(r"for k, v in network_posture_lines\(args\):\n\s+env = upsert_env_line\(env, k, v\)", fn)


def test_the_lines_change_the_templates_env_in_exactly_those_keys():
    env = ENV
    for k, v in drv.network_posture_lines(A(posture="production")):
        env = drv.upsert_env_line(env, k, v)
    before = {m.group(1): m.group(2) for m in re.finditer(r"^([A-Z][A-Z0-9_]*)=(.*)$", ENV, re.M)}
    after = {m.group(1): m.group(2) for m in re.finditer(r"^([A-Z][A-Z0-9_]*)=(.*)$", env, re.M)}
    moved = {k for k in after if before.get(k) != after[k]}
    assert moved == {k for k, _ in SIX}
    assert all(after[k] == v for k, v in SIX)
    assert env.count("\nSTAKING_ENABLED=") == 1                                  # one line each, never two (a twice-named key is refused by the staking driver)


def test_the_four_registry_names_are_mapped_by_no_compose_line():
    # a name the compose's environment: block maps shadows the env file's line (row 144's class); these are read from the file the registry loads whole
    for k in ("STAKING_ENABLED", "STAKING_REWARDS_ENABLED", "AGORA_DISTRIBUTIONS_ENABLED", "GOVERNANCE_WEIGHT_MODE"):
        assert not re.search(rf"^\s+{k}\s*:", TPL, re.M), f"the compose maps {k}: the env line would be shadowed"


def test_the_two_teg_gates_are_the_carriers_the_compose_maps():
    assert re.search(r"^\s+TEG_LEDGER_GATE_MODE:\s*\$\{FT_TEG_TEG_LEDGER_GATE_MODE\}\s*$", TPL, re.M)
    assert re.search(r"^\s+CROSS_TEG_PARTNER_RULE_MODE:\s*\$\{FT_TEG_CROSS_TEG_PARTNER_RULE_MODE\}\s*$", TPL, re.M)
    assert re.search(r"^FT_TEG_TEG_LEDGER_GATE_MODE=", ENV, re.M) and re.search(r"^FT_TEG_CROSS_TEG_PARTNER_RULE_MODE=", ENV, re.M)


def test_the_flag_exists_and_is_refused_on_a_sandbox():
    assert '"--no-network-posture"' in DRIVER and 'action="store_true"' in DRIVER[DRIVER.index('"--no-network-posture"'):][:200]
    assert re.search(r'getattr\(args, "no_network_posture", False\) and args\.posture != "production"', DRIVER)


# ── the check ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
GOOD_REG = {"STAKING_ENABLED": "false", "STAKING_REWARDS_ENABLED": "false", "AGORA_DISTRIBUTIONS_ENABLED": "false", "GOVERNANCE_WEIGHT_MODE": "member"}
GOOD_TEG = {"TEG_LEDGER_GATE_MODE": "enforce", "CROSS_TEG_PARTNER_RULE_MODE": "enforce"}


def _root(tmp_path, frames):
    for d, text in frames.items():
        (tmp_path / d).mkdir()
        (tmp_path / d / ".env.frame-test").write_text(text)
    return str(tmp_path)


def _reader(table):
    def read(container, names):
        env = table.get(container)
        return None if env is None else {k: v for k, v in env.items() if k in set(names)}
    return read


def test_a_frame_that_carries_the_posture_passes(tmp_path):
    root = _root(tmp_path, {"eu-1788764190": "FOO=1\n"})
    rows = chk.scan(root, read_container=_reader({"eu-registry": GOOD_REG, "eu-teg": GOOD_TEG}))
    assert rows == [("eu", "PASS", "every switch reads as the posture says")]


def test_a_frame_that_lacks_three_is_named_with_each_value(tmp_path):
    root = _root(tmp_path, {"rosa-1795897397": "FRAME_POSTURE=production\n"})
    reg = {k: v for k, v in GOOD_REG.items() if k != "GOVERNANCE_WEIGHT_MODE"}
    teg = {"TEG_LEDGER_GATE_MODE": "off", "CROSS_TEG_PARTNER_RULE_MODE": "shadow"}
    [(name, verdict, detail)] = chk.scan(root, read_container=_reader({"rosa-registry": reg, "rosa-teg": teg}))
    assert (name, verdict) == ("rosa", "LACKS")
    assert "GOVERNANCE_WEIGHT_MODE reads not set (the posture says member)" in detail
    assert "TEG_LEDGER_GATE_MODE reads off (the posture says enforce)" in detail
    assert "CROSS_TEG_PARTNER_RULE_MODE reads shadow (the posture says enforce)" in detail
    assert "STAKING_ENABLED" not in detail                                         # the ones that are right are not named


def test_a_wrong_value_is_a_lack_and_the_case_is_not_one(tmp_path):
    root = _root(tmp_path, {"a-1111111111": "", "b-2222222222": ""})
    wrong = dict(GOOD_REG, STAKING_REWARDS_ENABLED="true")
    shout = dict(GOOD_REG, GOVERNANCE_WEIGHT_MODE="MEMBER")
    rows = chk.scan(root, read_container=_reader({"a-registry": wrong, "a-teg": GOOD_TEG, "b-registry": shout, "b-teg": GOOD_TEG}))
    assert [(n, v) for n, v, _ in rows] == [("a", "LACKS"), ("b", "PASS")]
    assert "STAKING_REWARDS_ENABLED reads true (the posture says false)" in rows[0][2]


def test_a_sandbox_is_skipped_by_either_statement(tmp_path):
    root = _root(tmp_path, {"s1-1111111111": "FRAME_POSTURE=sandbox\n", "s2-2222222222": "REGISTRY_ENVIRONMENT=sandbox\n"})
    rows = chk.scan(root, read_container=_reader({}))
    assert [(n, v) for n, v, _ in rows] == [("s1", "SKIP"), ("s2", "SKIP")]


def test_a_frame_that_states_nothing_is_checked(tmp_path):
    root = _root(tmp_path, {"old-1111111111": "# no posture line\nFOO=1\n"})
    rows = chk.scan(root, read_container=_reader({"old-registry": {}, "old-teg": {}}))
    assert rows[0][1] == "LACKS"                                                   # an unset environment reads production (V0682 82-S4)


def test_a_frame_with_no_running_container_is_not_measured_and_never_a_pass(tmp_path):
    root = _root(tmp_path, {"gone-1111111111": ""})
    [(name, verdict, detail)] = chk.scan(root, read_container=_reader({}))
    assert verdict == "NOT MEASURED" and "the registry container does not run" in detail and "the teg container does not run" in detail


def test_one_unreadable_half_does_not_hide_a_lack_in_the_other(tmp_path):
    root = _root(tmp_path, {"half-1111111111": ""})
    [(_, verdict, detail)] = chk.scan(root, read_container=_reader({"half-registry": dict(GOOD_REG, STAKING_ENABLED="true")}))
    assert verdict == "LACKS" and "STAKING_ENABLED reads true" in detail and "the teg container does not run" in detail


def test_a_directory_that_is_not_a_frame_stack_is_not_read(tmp_path):
    root = _root(tmp_path, {"forgejo": "", "stack-ops": "", "eu-1788764190": ""})
    (tmp_path / "plain").mkdir()                                                   # no env file at all
    rows = chk.scan(root, read_container=_reader({"eu-registry": GOOD_REG, "eu-teg": GOOD_TEG}))
    assert [n for n, *_ in rows] == ["eu"]


def test_the_exit_code(tmp_path, monkeypatch, capsys):
    root = _root(tmp_path, {"eu-1788764190": "", "gone-1111111111": ""})
    monkeypatch.setattr(chk, "read_container_names", _reader({"eu-registry": GOOD_REG, "eu-teg": GOOD_TEG}))
    assert chk.main(["--root", root]) == 0                                         # pass + not measured: 0
    assert chk.main(["--root", root, "--strict"]) == 1                             # strict: not measured fails
    monkeypatch.setattr(chk, "read_container_names", _reader({"eu-registry": dict(GOOD_REG, GOVERNANCE_WEIGHT_MODE="lock"), "eu-teg": GOOD_TEG}))
    assert chk.main(["--root", root]) == 1                                         # a lack fails
    out = capsys.readouterr().out
    assert "LACKS" in out and "GOVERNANCE_WEIGHT_MODE reads lock" in out


def test_only_the_named_values_are_ever_read(tmp_path, monkeypatch):
    env_json = json.dumps(["PATH=/usr/bin", "MINT_PROXY_SECRET=s3cr3t-value", "STAKING_ENABLED=false", "GOVERNANCE_WEIGHT_MODE=member"])

    class R:
        returncode = 0
        stdout = "true|" + env_json

    monkeypatch.setattr(chk.subprocess, "run", lambda *a, **k: R())
    got = chk.read_container_names("eu-registry", ["STAKING_ENABLED", "GOVERNANCE_WEIGHT_MODE"])
    assert got == {"STAKING_ENABLED": "false", "GOVERNANCE_WEIGHT_MODE": "member"}
    assert "s3cr3t-value" not in json.dumps(got)
    R.stdout = "false|" + env_json
    assert chk.read_container_names("eu-registry", ["STAKING_ENABLED"]) is None   # a stopped container is not read
    R.returncode = 1
    R.stdout = ""
    assert chk.read_container_names("nobody", ["STAKING_ENABLED"]) is None

    f = tmp_path / "env"
    f.write_text("# FRAME_POSTURE=sandbox\nMINT_PROXY_SECRET=abc\nFRAME_POSTURE=production\nFRAME_POSTURE='sandbox'\nREGISTRY_ENVIRONMENT=\n")
    assert chk.read_file_names(str(f), chk.STATE_NAMES) == {"FRAME_POSTURE": "sandbox", "REGISTRY_ENVIRONMENT": ""}   # a comment is no line; the last line wins; nothing else is kept


def test_the_check_holds_the_drivers_table_and_no_copy_of_it():
    src = (HERE.parent / "network_posture_check.py").read_text(encoding="utf-8")
    assert "drv.NETWORK_POSTURE" in src
    for k in ("STAKING_ENABLED", "TEG_LEDGER_GATE_MODE", "member", "enforce"):
        assert f'"{k}"' not in src, f"the check names {k} itself: one list, the driver's, must stay the only one"
