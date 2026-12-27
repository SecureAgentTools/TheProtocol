"""89-OPX: the switch list names the ledger service's switches, gives a frame that is its own root a profile, and can be read
the other way round (a switch every operator carries and the list does not name)."""
from __future__ import annotations

import ast
import io
import pathlib
import re

import pytest

from agentvault_registry.services import cloud_provisioner as cp
from agentvault_registry.services import operator_switches as osw

SRC = pathlib.Path(osw.__file__).resolve().parents[1]
ELEVEN = {"OPA_ENFORCE": "true", "FUNDS_HOLD_MODE": "enforce", "TEG_FUNDS_HOLD_MODE": "enforce", "TEG_LEDGER_GATE_MODE": "enforce",
          "CROSS_TEG_PARTNER_RULE_MODE": "enforce", "OWNER_SUSPEND_MODE": "on", "REGULATOR_WRITE_MODE": "enforce",
          "REGULATORY_CERTIFICATES_MODE": "shadow", "PHYSICAL_PROFILES_MODE": "on", "COMPUTE_WORKLOADS_MODE": "on",
          "MACHINE_PROXY_MODE": "on"}
LEDGER = {"TEG_FUNDS_HOLD_MODE", "TEG_LEDGER_GATE_MODE", "CROSS_TEG_PARTNER_RULE_MODE"}
PROTECTIONS = {"OPA_ENFORCE", "FUNDS_HOLD_MODE", "TEG_FUNDS_HOLD_MODE", "TEG_LEDGER_GATE_MODE", "CROSS_TEG_PARTNER_RULE_MODE",
               "OWNER_SUSPEND_MODE"}


@pytest.fixture()
def doc():
    return osw.load()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("OPERATOR_SWITCH_PROFILE", "OPERATOR_SWITCHES_FILE") + cp.PARENT_POSTURE_KEYS:
        monkeypatch.delenv(k, raising=False)


def _profile(doc, name):
    return dict(l.split("=", 1) for l in osw.lines_for(name, doc))


def test_the_eleven_stand_in_production_and_the_ledgers_three_say_so(doc):
    got = _profile(doc, "production")
    assert {k: got.get(k) for k in ELEVEN} == ELEVEN
    assert {s["key"] for s in doc["switches"] if s.get("service") == "teg"} == LEDGER


def test_own_root_holds_the_protections_and_leaves_the_networks_words_to_the_frame(doc):
    got = _profile(doc, "own-root")
    assert {k: got.get(k) for k in PROTECTIONS} == {k: ELEVEN[k] for k in PROTECTIONS}
    assert not set(got) & (set(ELEVEN) - PROTECTIONS)
    assert not set(got) & {"STAKING_ENABLED", "GOVERNANCE_WEIGHT_MODE", "CODE_CHANGES_GOVERNING_REGISTRY", "COMMONS_ENABLED"}


def test_the_hold_moves_at_both_services_or_at_neither(doc):
    for name in doc["profiles"]:
        got = _profile(doc, name)
        assert got.get("FUNDS_HOLD_MODE") == got.get("TEG_FUNDS_HOLD_MODE"), name


@pytest.mark.parametrize("bad", ["ledger", "teg-layer", 1])
def test_an_unknown_service_is_refused(doc, bad):
    doc["switches"][0]["service"] = bad
    assert any("'service' is one of" in p for p in osw.validate(doc))


def test_a_list_without_the_new_field_reads_as_before(doc):
    for s in doc["switches"]:
        s.pop("service", None)
    doc.pop("elsewhere")
    assert osw.validate(doc) == []


# ── what a new operator is born with ──────────────────────────────────────
def _born(monkeypatch, profile, **parent):
    monkeypatch.setenv("OPERATOR_SWITCH_PROFILE", profile)
    for k, v in parent.items():
        monkeypatch.setenv(k, v)
    f = io.StringIO()
    cp._write_operator_posture(f)
    lines = [l for l in f.getvalue().split("\n") if "=" in l and not l.startswith("#")]
    assert len({l.split("=")[0] for l in lines}) == len(lines), "a key written twice leaves a roll refusing it"
    return dict(l.split("=", 1) for l in lines)


def test_a_production_frames_line_stays_and_staking_is_written_once(monkeypatch):
    born = _born(monkeypatch, "production", STAKING_ENABLED="true", AGORA_DISTRIBUTIONS_ENABLED="true")
    assert (born["STAKING_ENABLED"], born["AGORA_DISTRIBUTIONS_ENABLED"]) == ("false", "false")


def test_an_own_root_operator_follows_its_frame_for_staking_and_the_regulator_words(monkeypatch):
    born = _born(monkeypatch, "own-root", STAKING_ENABLED="false", STAKING_REWARDS_ENABLED="false", REGULATOR_WRITE_MODE="shadow")
    assert (born["STAKING_ENABLED"], born["STAKING_REWARDS_ENABLED"], born["REGULATOR_WRITE_MODE"]) == ("false", "false", "shadow")
    assert born["FUNDS_HOLD_MODE"] == "enforce"


def test_a_frame_that_names_no_staking_word_gives_none(monkeypatch):
    born = _born(monkeypatch, "own-root")
    assert not set(born) & {"STAKING_ENABLED", "STAKING_REWARDS_ENABLED", "AGORA_DISTRIBUTIONS_ENABLED", "REGULATOR_WRITE_MODE"}


# ── apply and compare against an operator's compose ──────────────────────
def _operator(tmp_path, name, env, teg=None, registry=None, override=None):
    d = tmp_path / name
    d.mkdir()
    (d / ".env.operator").write_text(env)

    def block(svc, values):
        return f"  {svc}:\n    env_file: .env.operator\n" + ("    environment:\n      <<: *common\n" + "".join(
            f'      {k}: "{v}"\n' for k, v in values.items()) if values else "")

    (d / "docker-compose.operator.yml").write_text(
        "services:\n" + block("registry", registry or {}) + block("teg-layer", dict(teg or {}, DATABASE_URL="${DB}")))
    if override:
        (d / "docker-compose.operator.opa.yml").write_text("services:\n" + block("registry", override))
    return d


def test_apply_refuses_a_compose_that_would_beat_the_env_file(tmp_path, doc):
    d = _operator(tmp_path, "a", "X=1\n", teg={"TEG_LEDGER_GATE_MODE": "shadow"})
    with pytest.raises(osw.ApplyRefused) as refused:
        osw.apply_to_env_file(str(d / ".env.operator"), "production", doc, bak_suffix="t")
    assert "TEG_LEDGER_GATE_MODE" in str(refused.value) and "teg-layer" in str(refused.value)
    assert (d / ".env.operator").read_text() == "X=1\n", "a refused apply writes nothing"


def test_apply_writes_the_ledgers_switches_and_moves_a_shadow_opa(tmp_path, doc):
    d = _operator(tmp_path, "a", "OPA_ENFORCE=false\n", teg={"TEG_LEDGER_GATE_MODE": "enforce"})
    r = osw.apply_to_env_file(str(d / ".env.operator"), "production", doc, bak_suffix="t")
    text = (d / ".env.operator").read_text()
    assert "TEG_LEDGER_GATE_MODE=enforce" in text and "TEG_FUNDS_HOLD_MODE=enforce" in text
    assert "OPA_ENFORCE" in r.replaced and "OPA_ENFORCE=true" in text


def test_the_override_file_wins_over_the_base_compose(tmp_path):
    d = _operator(tmp_path, "a", "", registry={"OPA_ENFORCE": "true"}, override={"OPA_ENFORCE": "false"})
    assert osw.compose_values(str(d))["registry"]["OPA_ENFORCE"] == "false"
    assert "DATABASE_URL" not in osw.compose_values(str(d))["teg"], "a variable comes from the env file"


def test_compare_counts_a_switch_the_compose_sets(tmp_path, doc):
    d = _operator(tmp_path, "a", "X=1\n", teg={"TEG_LEDGER_GATE_MODE": "enforce"})
    rep = osw.compare_env_text((d / ".env.operator").read_text(), "production", doc, osw.compose_values(str(d)))
    assert "TEG_LEDGER_GATE_MODE" in rep.same and "TEG_LEDGER_GATE_MODE" not in rep.missing


# ── the other direction ──────────────────────────────────────────────────
def test_compare_frame_names_what_every_operator_carries_and_the_list_does_not(tmp_path, doc, capsys):
    env = ("HAND_MADE_MODE=quiet\nSOME_WORD=enforce\nSTAKING_ENABLED=false\nCANARY_ENABLED=true\nLEGAL_SUITE_MODE=on\n"
           "JWT_SECRET_KEY=enforce\nPUBLIC_URL=https://x.example\n")
    a = _operator(tmp_path, "a", env + "ONLY_A_ENABLED=true\n", teg={"NEW_LEDGER_MODE": "enforce"})
    b = _operator(tmp_path, "b", env, teg={"NEW_LEDGER_MODE": "enforce"})
    names = osw.shared_unnamed("production", [str(a), str(b)], doc)
    assert names == ["HAND_MADE_MODE", "NEW_LEDGER_MODE", "SOME_WORD"]
    rc = osw._main(["--file", str(osw.default_path()), "compare-frame", "production", str(a), str(b)])
    out = capsys.readouterr().out
    assert rc == 1 and "HAND_MADE_MODE" in out
    assert "quiet" not in out and "x.example" not in out, "names only, never a value"


def test_a_frame_with_nothing_unnamed_exits_clean(tmp_path, doc, capsys):
    a = _operator(tmp_path, "a", "STAKING_ENABLED=false\nFX_ROUTE_ENABLED=true\n")
    frame = _frame(tmp_path, "net", "FX_ROUTE_ENABLED=true\n", {})
    assert osw._main(["--file", str(osw.default_path()), "compare-frame", "production", f"{a}@{frame}"]) == 0


def test_the_exceptions_cover_what_the_provisioner_writes_and_the_frame_passes_on(doc):
    written = set()
    for rel in ("services/cloud_provisioner.py", "core/operator_mail.py"):
        for m in re.finditer(r'["\']([A-Z][A-Z0-9_]*)=([^"\'\n\\]*)', (SRC / rel).read_text(encoding="utf-8")):
            if osw._SWITCH_NAME_RE.search(m.group(1)) or m.group(2).strip() in osw._SWITCH_WORDS:
                written.add(m.group(1))
    for k in cp.PARENT_POSTURE_KEYS:
        if osw._SWITCH_NAME_RE.search(k):
            written.add(k)
    named = osw.owned_keys("production", doc) | osw.retired_keys(doc) | osw.derived_keys(doc)
    named |= {f["key"] for f in osw.followed_entries("production", doc)}       # a followed switch is named too
    left = sorted(k for k in written if k not in named and not osw._excepted(k, doc))
    assert left == [], "every one of these would be reported on every frame: name it in the list or in 'elsewhere'"
    assert len(written) > 40     # the extractor sees the provisioner's lines


# ── a switch that follows the parent frame ────────────────────────────────
def _frame(tmp_path, name, env, environment):
    d = tmp_path / name
    d.mkdir()
    (d / ".env.frame-test").write_text(env)
    block = "".join(f"      {k}: {v}\n" for k, v in environment.items())
    (d / "docker-compose.frame-test.yml").write_text(
        f"services:\n  {name}-registry:\n    env_file: /x/.env.frame-test\n    environment:\n{block}"
        f"  {name}-nginx-registry:\n    environment:\n      OPA_ENFORCE: decoy\n")
    return d


def _parity(*operators):
    return osw._main(["--file", str(osw.default_path()), "compare-frame", "sandbox-parity", *operators])


def test_the_sandbox_parity_profile_holds_the_protections_and_follows_the_parent_for_the_policy_switch(doc):
    got = _profile(doc, "sandbox-parity")
    five = {"COCKPIT_DESK_ENABLED": "true", "FUNDS_HOLD_MODE": "enforce", "TEG_FUNDS_HOLD_MODE": "enforce",
            "TEG_LEDGER_GATE_MODE": "enforce", "CROSS_TEG_PARTNER_RULE_MODE": "enforce"}
    assert {k: got.get(k) for k in five} == five and "OPA_ENFORCE" not in got
    assert [f["key"] for f in osw.followed_entries("sandbox-parity", doc)] == ["OPA_ENFORCE", "FX_ROUTE_ENABLED"]
    for name in ("production", "own-root"):                                    # 89-PC: the route follows everywhere
        assert _profile(doc, name)["OPA_ENFORCE"] == "true"
        assert [f["key"] for f in osw.followed_entries(name, doc)] == ["FX_ROUTE_ENABLED"]


def test_an_operator_without_its_parents_exchange_route_is_named(tmp_path, capsys):
    frame = _frame(tmp_path, "net", "FX_ROUTE_ENABLED=true\n", {})
    a = _operator(tmp_path, "a", "FX_ROUTE_ENABLED=false\n")
    argv = ["--file", str(osw.default_path()), "compare-frame", "production", f"{a}@{frame}"]
    assert osw._main(argv) == 1
    assert "differs from its parent net (1): FX_ROUTE_ENABLED" in capsys.readouterr().out
    (a / ".env.operator").write_text("FX_ROUTE_ENABLED=true\n")
    assert osw._main(argv) == 0


def test_compare_frame_compares_a_followed_switch_with_the_operators_own_parent(tmp_path, capsys):
    a = _operator(tmp_path, "cloud-op-a", "OPA_ENFORCE=false\n")
    b = _operator(tmp_path, "cloud-op-b", "OPA_ENFORCE=false\n")
    shadow = _frame(tmp_path, "alpha", "FT_REG_OPA_ENFORCE=false\n", {"OPA_ENFORCE": "${FT_REG_OPA_ENFORCE}"})
    enforcing = _frame(tmp_path, "beta", "FT_REG_OPA_ENFORCE=true\n", {"OPA_ENFORCE": "${FT_REG_OPA_ENFORCE}"})
    assert _parity(f"{a}@{shadow}", f"{b}@{enforcing}") == 1
    out = capsys.readouterr().out
    assert "not in the list (0)" in out, "a followed switch is not an unnamed one"
    assert "cloud-op-a: differs from its parent alpha (0): -" in out
    assert "cloud-op-b: differs from its parent beta (1): OPA_ENFORCE" in out
    assert "false" not in out and "true" not in out, "names only, never a value"
    assert _parity(f"{a}@{shadow}") == 0


def test_a_followed_switch_that_cannot_be_compared_is_not_a_pass(tmp_path, capsys):
    a = _operator(tmp_path, "a", "OPA_ENFORCE=false\n")
    assert _parity(str(a)) == 2 and "not compared" in capsys.readouterr().out
    assert _parity(f"{a}@{tmp_path / 'gone'}") == 2 and "could not be read" in capsys.readouterr().out
    other = _frame(tmp_path, "gamma", "", {})
    (other / "docker-compose.frame-test.yml").write_text("services:\n  something:\n    image: x\n")
    assert _parity(f"{a}@{other}") == 2 and "could not be read" in capsys.readouterr().out


def test_a_parents_value_is_what_compose_would_give_its_service(tmp_path):
    f = _frame(tmp_path, "alpha", 'A="from-env"\nEMPTY=\nPLAIN_MODE=direct\n',
               {"ONE": "${A}", "TWO": "${MISSING:-fallback}", "THREE": "${EMPTY-kept}", "FOUR": "${EMPTY:-used}",
                "FIVE": '"literal"  # note'})
    got = osw.frame_values(str(f))
    assert [got.get(k) for k in ("ONE", "TWO", "THREE", "FOUR", "FIVE")] == ["from-env", "fallback", "", "used", "literal"]
    assert got["PLAIN_MODE"] == "direct", "the service's env_file"
    assert got.get("OPA_ENFORCE") is None, "the proxy's block is not the registry's"


def test_a_switch_cannot_have_a_value_and_follow_the_parent_in_one_profile(doc):
    doc["follows_parent"].append({"key": "FUNDS_HOLD_MODE", "profiles": ["production"], "added": "V0689", "note": "x"})
    assert any("already gives it a value" in p for p in osw.validate(doc))


def test_a_new_operator_inherits_the_policy_switch_unless_its_profile_gives_a_value(monkeypatch):
    assert _born(monkeypatch, "sandbox-parity", OPA_ENFORCE="true")["OPA_ENFORCE"] == "true"
    assert _born(monkeypatch, "sandbox-parity", OPA_ENFORCE="false")["OPA_ENFORCE"] == "false"
    assert _born(monkeypatch, "production", OPA_ENFORCE="false")["OPA_ENFORCE"] == "true"
    monkeypatch.delenv("OPERATOR_SWITCH_PROFILE")          # a sandbox frame as it is today: no list at all
    f = io.StringIO()
    cp._write_operator_posture(f)
    assert "OPA_ENFORCE=false\n" in f.getvalue()
