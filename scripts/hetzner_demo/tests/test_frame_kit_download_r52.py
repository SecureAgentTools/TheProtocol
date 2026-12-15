"""V0686 86-DK: the frame kit download is in the frame template, off (contract rule R52).

Production's EU and ASIA carry FRAME_KIT_ENABLED=true and the kit folder as a read-only mount by hand edits of their composes
(2026-12-15). A frame born from the template carries both as template lines: the registry mounts <stack dir>/frame-kit read-only at
/app/frame-kit (FRAME_KIT_DIR's default; nothing else mounts it), the compose carries FRAME_KIT_ENABLED from FT_REG_FRAME_KIT_ENABLED,
and the env template ships it as exactly false, so a new frame behaves as before until its operator places a kit and switches it on.
RED on stack 45e9c98d (the template before this change): the rule fails three times (the mount, the carried switch, the env line).
Every control below edits the template and must fail, or pass, for the reason it names.
"""
from __future__ import annotations

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("frame_template_contract_r52", ROOT / ".forgejo" / "checks" / "frame_template_contract.py")
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

TPL = (ROOT / "templates" / "frame-test" / "docker-compose.frame-test.yml.tmpl").read_text(encoding="utf-8")
ENV = (ROOT / "templates" / "frame-test" / "frame-test.env.tmpl").read_text(encoding="utf-8")
MOUNT = "      - {{STACK_DIR}}/frame-kit:/app/frame-kit:ro\n"
CARRY = "      FRAME_KIT_ENABLED: ${FT_REG_FRAME_KIT_ENABLED}\n"
LINE = "FT_REG_FRAME_KIT_ENABLED=false\n"


def _edit(text, old, new):
    assert text.count(old) == 1, f"the anchor {old!r} is in the template once"
    return text.replace(old, new)


def test_the_template_carries_the_kit_download_off():
    assert contract.frame_kit_contract(TPL, ENV) == []


def test_the_anchors_are_where_the_rule_reads_them():
    reg = contract._service_block(TPL, "registry")
    assert MOUNT in reg and CARRY in reg
    assert LINE in ENV
    assert TPL.count("/app/frame-kit") == 2  # the mount line and the comment above it name the path in the registry's block only
    assert "/app/frame-kit" not in TPL.replace(reg, "")


def test_without_the_mount_it_fails():
    out = contract.frame_kit_contract(_edit(TPL, MOUNT, ""), ENV)
    assert len(out) == 1 and "frame-kit:/app/frame-kit:ro" in out[0]


def test_a_writable_mount_fails():
    out = contract.frame_kit_contract(_edit(TPL, MOUNT, MOUNT.replace(":ro", "")), ENV)
    assert len(out) == 1 and "frame-kit:/app/frame-kit:ro" in out[0]


def test_a_mount_at_another_path_fails():
    out = contract.frame_kit_contract(_edit(TPL, MOUNT, MOUNT.replace("/app/frame-kit:", "/app/kit:")), ENV)
    assert len(out) == 1 and "frame-kit:/app/frame-kit:ro" in out[0]


def test_without_the_carried_switch_it_fails():
    out = contract.frame_kit_contract(_edit(TPL, CARRY, ""), ENV)
    assert len(out) == 1 and "FRAME_KIT_ENABLED" in out[0]


def test_a_compose_literal_instead_of_the_key_fails():
    out = contract.frame_kit_contract(_edit(TPL, CARRY, "      FRAME_KIT_ENABLED: \"false\"\n"), ENV)
    assert len(out) == 1 and "FT_REG_FRAME_KIT_ENABLED" in out[0]


def test_without_the_env_line_it_fails():
    out = contract.frame_kit_contract(TPL, _edit(ENV, LINE, ""))
    assert len(out) == 1 and "must have a FT_REG_FRAME_KIT_ENABLED=false line" in out[0]


def test_an_env_template_that_ships_it_on_fails():
    for value in ("true", "True", "1", "yes", ""):
        out = contract.frame_kit_contract(TPL, _edit(ENV, LINE, f"FT_REG_FRAME_KIT_ENABLED={value}\n"))
        assert len(out) == 1 and "exactly false" in out[0], value


def test_the_path_named_outside_the_registry_fails():
    teg = contract._service_block(TPL, "teg")
    out = contract.frame_kit_contract(_edit(TPL, teg, teg + "      # /app/frame-kit\n"), ENV)
    assert len(out) == 1 and "outside the registry" in out[0]


def test_a_template_without_a_registry_service_says_so():
    assert contract.frame_kit_contract("services:\n", ENV) == ["no {{REGISTRY_NAME}}-registry service"]
