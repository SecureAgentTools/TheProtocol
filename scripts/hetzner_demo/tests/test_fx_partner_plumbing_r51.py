"""V0686 86-PN (85-B4 findings 3 and 6): a partner root's settings are template keys (contract rule R51).

The 85-B4 proof stood up a second root and joined it to the sandbox by a treaty. The template and the sandbox composes had no
plumbing for what a swap between the two roots needs, so it was added by hand to each compose: FX_PARTNER_TEGS on the registry (the
partner TEG's address by trust domain), TEG_FX_PARTNERS on the TEG (the partner roots whose frames may use its FX routes) and the
partner's trust domain in the TEG's own TRUSTED_SPIFFE_DOMAINS (a TEG reads a forwarded certificate only from a domain in that
list; the registry and the event store keep theirs). R51: the template carries the three as keys, empty (a frame names its own
partners), and the TEG's trusted domains START FROM the shared list the rail extends (a TEG line of its own that did not would
stop trusting each frame the rail adds to the shared list). RED on stack 57a542c7 (the template before this change): the rule fails
six times (three compose lines, three env keys). Every control below edits the template and must fail, or pass, for the reason it
names.
"""
from __future__ import annotations

import importlib.util
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("frame_template_contract_r51", ROOT / ".forgejo" / "checks" / "frame_template_contract.py")
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

TPL = (ROOT / "templates" / "frame-test" / "docker-compose.frame-test.yml.tmpl").read_text(encoding="utf-8")
ENV = (ROOT / "templates" / "frame-test" / "frame-test.env.tmpl").read_text(encoding="utf-8")
TEG_PARTNERS = "      TEG_FX_PARTNERS: ${FT_TEG_TEG_FX_PARTNERS}\n"
TEG_TRUST = "      TRUSTED_SPIFFE_DOMAINS: ${FT_TRUSTED_SPIFFE_DOMAINS}${FT_TEG_EXTRA_TRUSTED_SPIFFE_DOMAINS}\n"
SHARED_TRUST = "      TRUSTED_SPIFFE_DOMAINS: ${FT_TRUSTED_SPIFFE_DOMAINS}\n"
REG_PARTNERS = "      FX_PARTNER_TEGS: ${FT_REG_FX_PARTNER_TEGS}\n"
KEYS = ("FT_REG_FX_PARTNER_TEGS", "FT_TEG_TEG_FX_PARTNERS", "FT_TEG_EXTRA_TRUSTED_SPIFFE_DOMAINS")


def _edit(text, old, new):
    assert text.count(old) == 1, f"the anchor {old!r} is in the template once"
    return text.replace(old, new)


def _edit_block(text, svc, old, new):
    block = contract._service_block(text, svc)
    assert block and block.count(old) == 1, f"the anchor {old!r} is in {svc}'s block once"
    return text.replace(block, block.replace(old, new))


def _line(key, value=""):
    return f"{key}={value}\n"


def test_the_template_carries_a_partner_roots_settings():
    assert contract.fx_partner_contract(TPL, ENV) == []


def test_the_anchors_are_where_the_rule_reads_them():
    teg, reg = contract._service_block(TPL, "teg"), contract._service_block(TPL, "registry")
    assert TEG_PARTNERS in teg and TEG_TRUST in teg and SHARED_TRUST not in teg
    assert REG_PARTNERS in reg
    for key in KEYS:
        assert _line(key) in ENV
    # the registry and the event store keep the shared list, and nothing outside the TEG reads the TEG-only extras
    assert SHARED_TRUST in reg
    assert "FT_TEG_EXTRA_TRUSTED_SPIFFE_DOMAINS" not in TPL.replace(teg, "")


def test_the_template_before_this_change_fails_six_times():
    # what stack 57a542c7 had: no partner plumbing in the compose, no keys in the env template
    old_tpl = _edit_block(_edit_block(_edit_block(TPL, "teg", TEG_PARTNERS, ""), "teg", TEG_TRUST, SHARED_TRUST), "registry", REG_PARTNERS, "")
    old_env = ENV
    for key in KEYS:
        old_env = _edit(old_env, _line(key), "")
    out = contract.fx_partner_contract(old_tpl, old_env)
    assert len(out) == 6, out


def test_a_teg_without_the_partner_roots_key_fails():
    out = contract.fx_partner_contract(_edit_block(TPL, "teg", TEG_PARTNERS, ""), ENV)
    assert len(out) == 1 and "TEG_FX_PARTNERS: ${FT_TEG_TEG_FX_PARTNERS}" in out[0], out


def test_a_registry_without_the_partner_tegs_key_fails():
    out = contract.fx_partner_contract(_edit_block(TPL, "registry", REG_PARTNERS, ""), ENV)
    assert len(out) == 1 and "FX_PARTNER_TEGS: ${FT_REG_FX_PARTNER_TEGS}" in out[0], out


def test_a_teg_on_the_shared_list_alone_fails():
    out = contract.fx_partner_contract(_edit_block(TPL, "teg", TEG_TRUST, SHARED_TRUST), ENV)
    assert len(out) == 1 and "the shared list plus the TEG-only extras" in out[0], out


@pytest.mark.parametrize("line", [
    "      TRUSTED_SPIFFE_DOMAINS: ${FT_TEG_EXTRA_TRUSTED_SPIFFE_DOMAINS}\n",                              # drops the shared list
    "      TRUSTED_SPIFFE_DOMAINS: ${FT_TEG_TRUSTED_SPIFFE_DOMAINS:-${FT_TRUSTED_SPIFFE_DOMAINS}}\n",      # the proof's hand edit: a TEG list of its own
    "      TRUSTED_SPIFFE_DOMAINS: ${FT_TEG_EXTRA_TRUSTED_SPIFFE_DOMAINS}${FT_TRUSTED_SPIFFE_DOMAINS}\n",  # the other order: a partner domain first
])
def test_a_teg_list_that_does_not_start_from_the_shared_list_fails(line):
    out = contract.fx_partner_contract(_edit_block(TPL, "teg", TEG_TRUST, line), ENV)
    assert len(out) >= 1 and any("the shared list plus the TEG-only extras" in o for o in out), out


def test_the_extras_read_by_the_registry_fail():
    tpl = _edit_block(TPL, "registry", SHARED_TRUST, "      TRUSTED_SPIFFE_DOMAINS: ${FT_TRUSTED_SPIFFE_DOMAINS}${FT_TEG_EXTRA_TRUSTED_SPIFFE_DOMAINS}\n")
    out = contract.fx_partner_contract(tpl, ENV)
    assert len(out) == 1 and "read outside the TEG" in out[0], out


@pytest.mark.parametrize("key", KEYS)
def test_a_missing_env_key_fails(key):
    out = contract.fx_partner_contract(TPL, _edit(ENV, _line(key), ""))
    assert len(out) == 1 and f"{key}= line" in out[0], out


@pytest.mark.parametrize("key,value", [("FT_REG_FX_PARTNER_TEGS", "x.theprotocol.cloud=https://x-nginx-teg:8443"),
                                       ("FT_TEG_TEG_FX_PARTNERS", "x.theprotocol.cloud"),
                                       ("FT_TEG_EXTRA_TRUSTED_SPIFFE_DOMAINS", ",x.theprotocol.cloud")])
def test_a_partner_named_in_the_template_fails(key, value):
    out = contract.fx_partner_contract(TPL, _edit(ENV, _line(key), _line(key, value)))
    assert len(out) == 1 and "each frame names its own partners" in out[0], out


def test_control_the_rule_does_not_ask_the_other_rules_questions():
    # the R50 text still reads: TEG_FX_PEERS carried and empty; R51 neither adds to nor removes from it
    assert contract.teg_environment_contract(TPL, ENV) == []
    assert contract.fx_partner_contract(TPL, ENV) == []


def test_control_a_template_without_a_teg_reports_it_once():
    out = contract.fx_partner_contract("services:\n", ENV)
    assert out == ["no {{REGISTRY_NAME}}-teg or {{REGISTRY_NAME}}-registry service"], out
