"""82-CA: the template contract's R31 reads the driver's resume branch as 82-CA left it, and still holds its order.

82-CA made main()'s resume branch load the provisioner for the image the frame runs (load_provisioner(<image>)). R31
looked for the bare call load_provisioner(), so the contract failed on a branch whose order was right (run 1590). The rule
now finds the call with any argument and holds the order it exists for in full: the branch asks
template_shape.resume_shape_refusal(), dies on its sentence, and only then loads the provisioner.
RED before the fix: the gate printed "R31 the driver's resume branch must ..." for this driver, and the gate had no
resume_guard_order. Each control is this driver with one change; each fails R31, and the gate run fails on R31 alone.
Run: python3 -m pytest -q -p no:cacheprovider scripts/hetzner_demo/test_contract_r31_resume_order.py
"""
import importlib.util
import os
import re
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
GATE = os.path.join(ROOT, ".forgejo", "checks", "frame_template_contract.py")
DRIVER = os.path.join(HERE, "standup_driver.py")

_spec = importlib.util.spec_from_file_location("frame_template_contract_r31", GATE)
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

with open(DRIVER, encoding="utf-8") as _fh:
    SRC = _fh.read()

ASK = '        _shape_refusal = resume_shape_refusal(_sd, meta.get("name") or args.name)\n'
DIE = "        if _shape_refusal:\n            die(_shape_refusal, code=2)\n"
LOAD = re.search(r"^        prov = load_provisioner\(.*\n", SRC, re.M).group(0)
FAILS = [contract.R31_DRIVER_SENTENCE]


def _once(src, old, new):
    """Replace exactly one occurrence, or fail: a control whose edit did nothing would pass for the wrong reason."""
    assert src.count(old) == 1, f"{src.count(old)} occurrences of {old!r}"
    return src.replace(old, new)


def test_the_branch_reads_ask_then_die_then_load():
    # the controls below cut these exact lines; each is in the driver once, in this order, inside the resume branch
    branch = contract._R31_BRANCH_RE.search(SRC).group(1)
    assert all(SRC.count(part) == 1 and part in branch for part in (ASK, DIE, LOAD))
    assert branch.index(ASK) < branch.index(DIE) < branch.index(LOAD)
    assert "load_provisioner(_e.get(\"FT_REG_IMAGE\") or args.registry_image)" in LOAD, "82-CA's call, with its argument"


def test_the_driver_as_it_is_passes():
    assert contract.resume_guard_order(SRC) == []


def test_the_bare_call_of_the_older_driver_passes_too():
    assert contract.resume_guard_order(_once(SRC, LOAD, "        prov = load_provisioner()\n")) == []


def test_a_name_that_only_ends_in_the_loader_is_not_the_load():
    early = "        _x = preload_provisioner(_sd)\n"
    assert contract.resume_guard_order(_once(SRC, ASK, early + ASK)) == []


@pytest.mark.parametrize("label,edit", [
    ("the load before the question", lambda s: _once(_once(s, LOAD, ""), ASK, LOAD + ASK)),
    ("the load between the question and the death", lambda s: _once(_once(s, LOAD, ""), DIE, LOAD + DIE)),
    ("the death after the load", lambda s: _once(_once(s, DIE, ""), LOAD, LOAD + DIE)),
    ("no death on the sentence", lambda s: _once(s, DIE, "        if _shape_refusal:\n            log(_shape_refusal)\n")),
    ("no question", lambda s: _once(s, ASK, "        _shape_refusal = None\n")),
    ("no load in the branch", lambda s: _once(s, LOAD, "        prov = None\n")),
    ("no resume branch", lambda s: _once(s, '_sd = args.resume_stack_dir.rstrip("/")', "_sd = args.resume_stack_dir")),
])
def test_each_control_fails_r31(label, edit):
    assert contract.resume_guard_order(edit(SRC)) == FAILS, label


def _gate(driver_path=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("FRAME_TEMPLATE_CONTRACT_")}
    if driver_path:
        env["FRAME_TEMPLATE_CONTRACT_DRIVER"] = str(driver_path)
    run = subprocess.run([sys.executable, GATE], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    out = run.stdout + run.stderr
    return run.returncode, out, {ln.strip() for ln in out.splitlines() if ln.strip().startswith("✗")}


def test_the_gate_passes_r31_on_this_tree_and_fails_on_the_swap_alone(tmp_path):
    rc, out, real = _gate()
    assert "R31 ok" in out and not any(f.startswith("✗ R31") for f in real), out[-2000:]
    swapped = tmp_path / "standup_driver.py"
    swapped.write_text(_once(_once(SRC, LOAD, ""), ASK, LOAD + ASK), encoding="utf-8")
    rc_s, out_s, failed = _gate(swapped)
    assert rc_s != 0, out_s[-2000:]
    assert failed - real == {f"✗ R31 {contract.R31_DRIVER_SENTENCE}"}, out_s[-2000:]
