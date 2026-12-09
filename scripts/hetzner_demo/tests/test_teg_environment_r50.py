"""V0682 82-S4 (F24 of the 12-04 plan, and the template's TEG keys): the frame's TEG runs as production (contract
rule R50; numbered R48 when written, R50 since the V0682 cut merged V0681's R47 and R48).

The TEG read ENVIRONMENT unset as development and ran its development branches on every frame; it reads it as
production now (AgentVault agentvault_teg_layer_mvp core/environment.py). A production TEG stops at boot when its
database sets no 15 s statement timeout (main.py's engine-invariant check), and no TEG database the template made set
one. R50: the template states no environment for the TEG but production, the TEG database's command sets
-c statement_timeout=15000, and the TEG carries TEG_FX_PEERS from FT_TEG_TEG_FX_PEERS, empty in the template (each
frame names its own FX pair and caps). RED on stack 29159f60 (the template before this change): the rule fails three times
(no timeout, TEG_FX_PEERS not carried, no env template line). Every control below edits the template and must fail, or
pass, for the reason it names.
"""
from __future__ import annotations

import importlib.util
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("frame_template_contract_r50", ROOT / ".forgejo" / "checks" / "frame_template_contract.py")
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

TPL = (ROOT / "templates" / "frame-test" / "docker-compose.frame-test.yml.tmpl").read_text(encoding="utf-8")
ENV = (ROOT / "templates" / "frame-test" / "frame-test.env.tmpl").read_text(encoding="utf-8")
TIMEOUT = "-c statement_timeout=15000 "
CARRY_FX = "      TEG_FX_PEERS: ${FT_TEG_TEG_FX_PEERS}\n"
FX_LINE = "FT_TEG_TEG_FX_PEERS=\n"


def _edit(text, old, new):
    assert text.count(old) == 1, f"the anchor {old!r} is in the template once"
    return text.replace(old, new)


def _edit_block(text, svc, old, new):
    block = contract._service_block(text, svc)
    assert block and block.count(old) == 1, f"the anchor {old!r} is in {svc}'s block once"
    return text.replace(block, block.replace(old, new))


def _with_environment(value, env=ENV):
    return contract.teg_environment_contract(_edit(TPL, CARRY_FX, CARRY_FX + f"      ENVIRONMENT: {value}\n"), env)


def test_the_template_gives_the_teg_what_production_asks():
    assert contract.teg_environment_contract(TPL, ENV) == []


def test_the_anchors_are_where_the_rule_reads_them():
    assert TIMEOUT in contract._service_block(TPL, "teg-db")
    assert TIMEOUT not in contract._service_block(TPL, "db")            # the registry's database is not the TEG's
    assert CARRY_FX in contract._service_block(TPL, "teg") and FX_LINE in ENV


def test_a_teg_database_without_the_timeout_fails():
    out = contract.teg_environment_contract(_edit_block(TPL, "teg-db", TIMEOUT, ""), ENV)
    assert len(out) == 1 and "statement_timeout=15000" in out[0], out


@pytest.mark.parametrize("other", ["-c statement_timeout=0 ", "-c statement_timeout=150000 ", "-c statement_timeout=15s "])
def test_another_timeout_fails(other):
    out = contract.teg_environment_contract(_edit_block(TPL, "teg-db", TIMEOUT, other), ENV)
    assert len(out) == 1 and "statement_timeout=15000" in out[0], out


def test_the_timeout_on_the_registrys_database_does_not_count():
    tpl = _edit_block(_edit_block(TPL, "teg-db", TIMEOUT, ""), "db", "postgres -c ", "postgres " + TIMEOUT + "-c ")
    out = contract.teg_environment_contract(tpl, ENV)
    assert len(out) == 1 and "statement_timeout=15000" in out[0], out


@pytest.mark.parametrize("value", ["development", "staging", '"development"'])
def test_a_teg_that_states_development_or_staging_fails(value):
    out = _with_environment(value)
    assert len(out) == 1 and "the TEG states ENVIRONMENT=" in out[0], out


def test_an_environment_from_the_env_template_is_read_there():
    out = _with_environment("${FT_TEG_ENVIRONMENT}", ENV + "FT_TEG_ENVIRONMENT=development\n")
    assert len(out) == 1 and "'development'" in out[0], out


def test_an_environment_default_is_read_when_the_env_template_has_no_line():
    out = _with_environment("${FT_TEG_ENVIRONMENT:-staging}")
    assert len(out) == 1 and "'staging'" in out[0], out


def test_control_a_teg_that_states_production_passes():
    assert _with_environment("production") == []


def test_control_an_empty_environment_from_the_env_template_passes():
    assert _with_environment("${FT_TEG_ENVIRONMENT}", ENV + "FT_TEG_ENVIRONMENT=\n") == []


def test_fx_peers_not_carried_fails():
    out = contract.teg_environment_contract(_edit(TPL, CARRY_FX, ""), ENV)
    assert len(out) == 1 and "TEG_FX_PEERS: ${FT_TEG_TEG_FX_PEERS}" in out[0], out


def test_no_fx_peers_line_fails():
    out = contract.teg_environment_contract(TPL, _edit(ENV, FX_LINE, ""))
    assert len(out) == 1 and "FT_TEG_TEG_FX_PEERS= line" in out[0], out


def test_fx_peers_named_in_the_template_fail():
    out = contract.teg_environment_contract(TPL, _edit(ENV, FX_LINE, "FT_TEG_TEG_FX_PEERS=asia.theprotocol.cloud=1000\n"))
    assert len(out) == 1 and "each frame names its own FX pair" in out[0], out


def test_control_a_commented_fx_peers_line_is_no_line():
    out = contract.teg_environment_contract(TPL, _edit(ENV, FX_LINE, "# FT_TEG_TEG_FX_PEERS=\n"))
    assert len(out) == 1 and "FT_TEG_TEG_FX_PEERS= line" in out[0], out
