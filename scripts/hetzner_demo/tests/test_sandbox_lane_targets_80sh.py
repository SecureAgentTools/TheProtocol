"""V0681 80-SH: the frame template names no sandbox target, so a production frame proxies to no sandbox.

The template's FT_REG_SANDBOX_A_INTERNAL_URL and FT_REG_SANDBOX_B_INTERNAL_URL both named registry-test, the registry's own
alias. Four production frames therefore forwarded the public /api/v1/sandbox/{a,b} lanes into themselves (the registry's own
guard is AgentVault v0681/80-sh-sandbox-lane-guards). Now:
  * the template declares both carriers empty (contract R48);
  * the standup driver names a sandbox-posture frame's own Registry A, the API tutorials' design (80-AT), and nothing on a
    production frame (sandbox_lane_lines);
  * the writers use the carriers the compose maps onto the registry. A raw SANDBOX_*_INTERNAL_URL line is shadowed by that
    mapping (row 144's class), which is how 80-AT found sbx-alpha's Registry B lane reaching sbx-alpha itself.
RED on origin/master (b8087be6): the template names registry-test twice, and no sandbox_lane_lines or sandbox_target_contract
exists. The writers write the raw, shadowed names.
"""
import importlib.util
import pathlib
import re

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
_spec = importlib.util.spec_from_file_location("standup_driver_80sh", HERE.parent / "standup_driver.py")
drv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drv)
_cspec = importlib.util.spec_from_file_location("frame_template_contract_80sh", ROOT / ".forgejo" / "checks" / "frame_template_contract.py")
contract = importlib.util.module_from_spec(_cspec)
_cspec.loader.exec_module(contract)

ENV = (ROOT / "templates" / "frame-test" / "frame-test.env.tmpl").read_text(encoding="utf-8")
TPL = (ROOT / "templates" / "frame-test" / "docker-compose.frame-test.yml.tmpl").read_text(encoding="utf-8")
DRIVER = (HERE.parent / "standup_driver.py").read_text(encoding="utf-8")
PAIR = (ROOT / "scripts" / "distribution" / "frame-sandbox.py").read_text(encoding="utf-8")


def test_the_template_names_no_sandbox_target():
    assert contract.sandbox_target_contract(ENV, TPL) == []
    for k in contract.SANDBOX_TARGET_KEYS:
        assert re.search(rf"^{k}=$", ENV, re.M), f"{k} is declared, and empty"


def test_r47_fails_a_template_that_names_one_and_one_that_drops_a_line():
    named = ENV.replace("FT_REG_SANDBOX_A_INTERNAL_URL=\n", "FT_REG_SANDBOX_A_INTERNAL_URL=http://registry-test:8000\n")
    assert [x for x in contract.sandbox_target_contract(named, TPL) if "FT_REG_SANDBOX_A_INTERNAL_URL=http://registry-test:8000" in x]
    dropped = ENV.replace("FT_REG_SANDBOX_B_INTERNAL_URL=\n", "")
    assert [x for x in contract.sandbox_target_contract(dropped, TPL) if "no FT_REG_SANDBOX_B_INTERNAL_URL line" in x]
    unmapped = TPL.replace("${FT_REG_SANDBOX_B_INTERNAL_URL}", "")
    assert [x for x in contract.sandbox_target_contract(ENV, unmapped) if "never maps ${FT_REG_SANDBOX_B_INTERNAL_URL}" in x]


def test_the_driver_names_the_lanes_by_posture():
    assert drv.sandbox_lane_lines("production") == [("FT_REG_SANDBOX_A_INTERNAL_URL", ""), ("FT_REG_SANDBOX_B_INTERNAL_URL", "")]
    assert drv.sandbox_lane_lines("sandbox") == [("FT_REG_SANDBOX_A_INTERNAL_URL", "http://registry-test:8000")]


def test_the_standup_applies_them_to_the_rendered_env():
    fn = DRIVER[DRIVER.index("def mutate_rendered("):]
    fn = fn[:fn.index("\ndef ", 1)]
    assert re.search(r"for k, v in sandbox_lane_lines\(args\.posture\):\n\s+env = upsert_env_line\(env, k, v\)", fn)


def test_the_writers_use_the_carriers_the_compose_maps():
    env = dict(drv.tester_self_env("nwsbx", "k" * 40, drv.new_tester_fixture_secrets()))
    assert env["FT_REG_SANDBOX_A_INTERNAL_URL"] == "http://registry-test:8000"
    assert "SANDBOX_A_INTERNAL_URL" not in env                                   # the shadowed raw name, no longer written
    assert '("FT_REG_SANDBOX_B_INTERNAL_URL", f"http://{b}-registry:8000")' in PAIR
    assert '("SANDBOX_B_INTERNAL_URL",' not in PAIR
    for k in contract.SANDBOX_TARGET_KEYS:                                       # and the compose does map them
        assert f"{k.replace('FT_REG_', '')}: ${{{k}}}" in TPL
