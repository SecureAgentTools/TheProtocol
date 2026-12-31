"""V0687 87-EV: the switches of the audit grants and of the acts under a treaty are in the frame template (contract rule R53).

The operator manual tells an operator to set AUDIT_GRANTS_MODE, TREATY_A2A_MODE, TREATY_AUDIT_GRANTS_MODE and TREATY_GUILD_MODE, and the
template named none of them. It carries each now, off, so a new frame behaves as before and its operator finds the line to change. The
names are the manual's own, with no FT_REG_ before them. Measured with `docker compose config` on 2026-12-19: where the compose takes a
value from FT_REG_<name>, a plain `<name>=on` line in the same env file does nothing, because a value in `environment:` beats the env file;
where the compose takes it from the line of its own name, the line counts, as it does in a frame rendered before this change.
RED on stack 934c8071 (the template before this change): the rule fails eight times (four compose lines, four env lines).
Every control below edits the template and must fail, or pass, for the reason it names.
"""
from __future__ import annotations

import importlib.util
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("frame_template_contract_r53", ROOT / ".forgejo" / "checks" / "frame_template_contract.py")
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

TPL = (ROOT / "templates" / "frame-test" / "docker-compose.frame-test.yml.tmpl").read_text(encoding="utf-8")
ENV = (ROOT / "templates" / "frame-test" / "frame-test.env.tmpl").read_text(encoding="utf-8")
NAMES = ("AUDIT_GRANTS_MODE", "TREATY_A2A_MODE", "TREATY_AUDIT_GRANTS_MODE", "TREATY_GUILD_MODE")
BORN = {"AUDIT_GRANTS_MODE": "on", "TREATY_A2A_MODE": "off", "TREATY_AUDIT_GRANTS_MODE": "off", "TREATY_GUILD_MODE": "off"}


def _carry(name, source=None):
    return f"      {name}: ${{{source or name}}}\n"


def _edit(text, old, new):
    assert text.count(old) == 1, f"the anchor {old!r} is in the template once"
    return text.replace(old, new)


def test_the_template_carries_the_switches_with_their_born_values():
    """V0691: audit grants are born on, as the running networks have them; the acts under a treaty off."""
    assert contract.TREATY_SWITCHES == NAMES
    assert contract.treaty_switches_contract(TPL, ENV) == []


def test_the_anchors_are_where_the_rule_reads_them():
    reg = contract._service_block(TPL, "registry")
    for name in NAMES:
        assert _carry(name) in reg and f"\n{name}={BORN[name]}\n" in ENV
        assert name not in TPL.replace(reg, ""), f"{name} is the registry's alone"


def test_the_template_before_this_change_fails_eight_times():
    old_tpl, old_env = TPL, ENV
    for name in NAMES:
        old_tpl, old_env = _edit(old_tpl, _carry(name), ""), _edit(old_env, f"\n{name}={BORN[name]}\n", "\n")
    out = contract.treaty_switches_contract(old_tpl, old_env)
    assert len(out) == 8, out


@pytest.mark.parametrize("name", NAMES)
def test_without_the_compose_line_it_fails(name):
    out = contract.treaty_switches_contract(_edit(TPL, _carry(name), ""), ENV)
    assert len(out) == 1 and f"must carry {name}: ${{{name}}}" in out[0], out


@pytest.mark.parametrize("name", NAMES)
def test_without_the_env_line_it_fails(name):
    out = contract.treaty_switches_contract(TPL, _edit(ENV, f"\n{name}={BORN[name]}\n", "\n"))
    assert len(out) == 1 and f"must have one {name}={BORN[name]} line (it has 0)" in out[0], out


@pytest.mark.parametrize("name, value", [(n, v) for n in NAMES for v in ("on", "off", "closing", "", "false") if v != BORN[n]])
def test_a_frame_born_with_another_value_fails(name, value):
    out = contract.treaty_switches_contract(TPL, _edit(ENV, f"\n{name}={BORN[name]}\n", f"\n{name}={value}\n"))
    assert len(out) == 1 and f"{name}={value!r} in the template" in out[0], out


@pytest.mark.parametrize("name", NAMES)
def test_a_line_that_stands_twice_fails(name):
    out = contract.treaty_switches_contract(TPL, ENV + f"{name}=off\n")
    assert len(out) == 1 and "(it has 2)" in out[0], out


@pytest.mark.parametrize("name", NAMES)
def test_the_prefixed_spelling_fails(name):
    # the usual shape of this template: the compose takes the value from FT_REG_<name>, and the manual's line would do nothing
    out = contract.treaty_switches_contract(_edit(TPL, _carry(name), _carry(name, f"FT_REG_{name}")),
                                            _edit(ENV, f"\n{name}={BORN[name]}\n", f"\nFT_REG_{name}={BORN[name]}\n"))
    assert len(out) == 3 and any("two lines for one switch" in o for o in out), out


@pytest.mark.parametrize("name", NAMES)
def test_a_prefixed_twin_beside_the_line_fails(name):
    out = contract.treaty_switches_contract(TPL, ENV + f"FT_REG_{name}=off\n")
    assert len(out) == 1 and "two lines for one switch" in out[0], out


def test_a_compose_literal_instead_of_the_line_fails():
    out = contract.treaty_switches_contract(_edit(TPL, _carry("TREATY_GUILD_MODE"), '      TREATY_GUILD_MODE: "off"\n'), ENV)
    assert len(out) == 1 and "TREATY_GUILD_MODE" in out[0], out


def test_another_services_line_does_not_count():
    teg = contract._service_block(TPL, "teg")
    moved = _edit(TPL, _carry("TREATY_A2A_MODE"), "").replace(
        teg, teg.replace("    environment:\n", "    environment:\n" + _carry("TREATY_A2A_MODE"), 1))
    assert _carry("TREATY_A2A_MODE") in contract._service_block(moved, "teg")
    out = contract.treaty_switches_contract(moved, ENV)
    assert len(out) == 1 and "the registry's environment must carry TREATY_A2A_MODE" in out[0], out


def test_a_template_without_a_registry_says_so():
    out = contract.treaty_switches_contract(TPL.replace("  {{REGISTRY_NAME}}-registry:\n", "  {{REGISTRY_NAME}}-other:\n"), ENV)
    assert out == ["no {{REGISTRY_NAME}}-registry service"]


def test_control_the_rule_leaves_the_neighbours_to_their_own_rules():
    assert contract.fx_partner_contract(TPL, ENV) == [] and contract.frame_kit_contract(TPL, ENV) == []
