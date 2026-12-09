"""V0682 82-S4 (F9 of the 12-04 plan): a template that turns the gateway float keeper on gives it its other env inputs
(contract rule R49; numbered R47 when written, R49 since the V0682 cut merged V0681's R47 and R48).

The keeper (AgentVault background_tasks/gateway_float_keeper.py) runs only when GATEWAY_KEEPER_ENABLED, the passport
switch EXCHANGE_PASSPORT_ENABLED and TEG_API_BASE_URL are set and its console toggle is on. The frame template turned the
first on for every frame and never set the second, so no template-born frame's keeper ever started. The registry reads
the passport as on only when it is exactly true, so a passport line reads true or false. RED on stack master 7b8b5c38:
the template as it was fails the rule twice (no passport line, no passport carried to the registry). Every control below
edits the template and must fail, or pass, for the reason it names.
"""
from __future__ import annotations

import importlib.util
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("frame_template_contract_r49", ROOT / ".forgejo" / "checks" / "frame_template_contract.py")
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

TPL = (ROOT / "templates" / "frame-test" / "docker-compose.frame-test.yml.tmpl").read_text(encoding="utf-8")
ENV = (ROOT / "templates" / "frame-test" / "frame-test.env.tmpl").read_text(encoding="utf-8")
PASSPORT = "FT_REG_EXCHANGE_PASSPORT_ENABLED=true\n"
KEEPER = "FT_REG_GATEWAY_KEEPER_ENABLED=true\n"
TEG = "FT_REG_TEG_API_BASE_URL=https://{{REGISTRY_NAME}}-nginx-teg:8443\n"
CARRY_PASSPORT = "      EXCHANGE_PASSPORT_ENABLED: ${FT_REG_EXCHANGE_PASSPORT_ENABLED}\n"
CARRY_KEEPER = "      GATEWAY_KEEPER_ENABLED: ${FT_REG_GATEWAY_KEEPER_ENABLED}\n"
CARRY_TEG = "      TEG_API_BASE_URL: ${FT_REG_TEG_API_BASE_URL}\n"


def _edit(text, old, new):
    assert text.count(old) == 1, f"the anchor {old!r} is in the template once"
    return text.replace(old, new)


def test_the_template_gives_the_keeper_all_its_inputs():
    assert contract.keeper_inputs_contract(TPL, ENV) == []


def test_the_anchors_are_in_the_registry_block():
    reg = contract._service_block(TPL, "registry")
    assert reg and CARRY_PASSPORT in reg and CARRY_KEEPER in reg and CARRY_TEG in reg
    assert PASSPORT in ENV and KEEPER in ENV and TEG in ENV


def test_no_passport_line_with_the_keeper_on_fails():
    out = contract.keeper_inputs_contract(TPL, _edit(ENV, PASSPORT, ""))
    assert len(out) == 1 and "without FT_REG_EXCHANGE_PASSPORT_ENABLED=true" in out[0], out


@pytest.mark.parametrize("value", ["yes", "1", "on", "TRUE ish"])
def test_a_passport_the_venue_reads_as_off_fails_twice(value):
    out = contract.keeper_inputs_contract(TPL, _edit(ENV, PASSPORT, f"FT_REG_EXCHANGE_PASSPORT_ENABLED={value}\n"))
    assert len(out) == 2 and "write true or false" in out[0] and "would never start" in out[1], out


def test_the_passport_off_with_the_keeper_on_fails():
    out = contract.keeper_inputs_contract(TPL, _edit(ENV, PASSPORT, "FT_REG_EXCHANGE_PASSPORT_ENABLED=false\n"))
    assert len(out) == 1 and "would never start" in out[0], out


def test_true_in_any_case_passes():
    assert contract.keeper_inputs_contract(TPL, _edit(ENV, PASSPORT, "FT_REG_EXCHANGE_PASSPORT_ENABLED=True\n")) == []


@pytest.mark.parametrize("carrier, name", [(CARRY_PASSPORT, "EXCHANGE_PASSPORT_ENABLED"), (CARRY_KEEPER, "GATEWAY_KEEPER_ENABLED"),
                                           (CARRY_TEG, "TEG_API_BASE_URL")])
def test_an_input_the_compose_does_not_carry_fails(carrier, name):
    out = contract.keeper_inputs_contract(_edit(TPL, carrier, ""), ENV)
    assert len(out) == 1 and f"{name}: ${{FT_REG_{name}}}" in out[0], out


def test_an_empty_teg_url_fails():
    out = contract.keeper_inputs_contract(TPL, _edit(ENV, TEG, "FT_REG_TEG_API_BASE_URL=\n"))
    assert len(out) == 1 and "without FT_REG_TEG_API_BASE_URL" in out[0], out


def test_control_the_keeper_off_needs_no_passport():
    env = _edit(_edit(ENV, KEEPER, "FT_REG_GATEWAY_KEEPER_ENABLED=false\n"), PASSPORT, "")
    assert contract.keeper_inputs_contract(TPL, env) == []


def test_control_the_keeper_off_still_refuses_a_passport_spelled_yes():
    env = _edit(_edit(ENV, KEEPER, "FT_REG_GATEWAY_KEEPER_ENABLED=false\n"), PASSPORT, "FT_REG_EXCHANGE_PASSPORT_ENABLED=yes\n")
    out = contract.keeper_inputs_contract(TPL, env)
    assert len(out) == 1 and "write true or false" in out[0], out


def test_control_a_commented_passport_line_is_no_line():
    out = contract.keeper_inputs_contract(TPL, _edit(ENV, PASSPORT, "# FT_REG_EXCHANGE_PASSPORT_ENABLED=true\n"))
    assert len(out) == 1 and "without FT_REG_EXCHANGE_PASSPORT_ENABLED=true" in out[0], out
