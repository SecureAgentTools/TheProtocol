"""V0671 71-T1 (Guild gwo_11c8904ac46b7bd4cbbe4da7), part 1: CI's skip rule is checked on EVERY test file, not only the ones that name a *_TEST_DB variable.

V0669 T3 (tests/test_ci_skip_allowance_v0669.py) runs the files that name one of the test-database helper's variables with all of them unset and compares their
SKIPPED lines with ci.yml's ALLOW literal. A file that skips for any other reason (a binary the CI image lacks, a repo file the CI layout does not carry, a
daemon, a skip written through a helper) is outside that scan and goes green here and red in CI: the same two failures of 11-17 by another door. Measured on
the V0670 cut in CI's posture (every helper variable unset): 58 files skip at COLLECTION (module-level skips of any reason; three of them, test_opa_verifier_rego_v0666,
test_test_databases_real_docker_v0667 and test_repo_accounts_forgejo_v0666, name no helper variable, so the scan never saw them) and 45 further files hold a skip
construct the scan does not cover (14 of them skip at run time and are in ALLOW).

Two measurements, each totalled per file exactly as ci.yml totals them, each judged by the existing pure rule (`problems`, imported from the V0669 test):
  * the collection census: `pytest tests --collect-only -rs` over the whole tree (every module-level skip, whatever its reason);
  * the run-time census: every file outside the helper scan that holds a skip construct, run once together (CI's posture).
Controls: a doctored ALLOW (one measured entry removed) is refused naming the file; and a synthetic tests directory with a module-level skip that names no database
variable, and one with a run-time skip, are each refused by the same measurement (the instrument sees both doors). Where ci.yml is not beside this tree the measured
checks skip with their named reason; the pure parts always run.
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
import re
import subprocess
import sys
from typing import Dict, List, Set

import pytest

HERE = pathlib.Path(__file__).resolve().parent
REGISTRY = HERE.parent
CI_YML = REGISTRY.parent / ".forgejo" / "workflows" / "ci.yml"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_DB = _load("_test_databases_v0671", REGISTRY / "scripts" / "test_databases.py")
_V0669 = _load("_ci_skip_allowance_v0669", HERE / "test_ci_skip_allowance_v0669.py")
parse_allow, skips_of, problems = _V0669.parse_allow, _V0669.skips_of, _V0669.problems

# every spelling of a skip a test file can hold (a call, a mark, an import that skips, a unittest skip)
_SKIP_CONSTRUCT = re.compile(r"pytest\.skip\(|skipif|importorskip|mark\.skip\b|\.skipTest\(|\bpytest_skip|\bskip_if|\bskip_unless|@unittest\.skip")


def _ci_env() -> Dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _DB.KNOWN}


def _pytest(args: List[str], cwd: pathlib.Path, timeout: int) -> str:
    r = subprocess.run([sys.executable, "-m", "pytest", *args, "-q", "-rs", "-p", "no:cacheprovider", "-o", "asyncio_mode=auto", "--no-cov"],
                       cwd=cwd, env=_ci_env(), capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


def helper_scan_files(tests: pathlib.Path) -> Set[str]:
    return {f for files in _DB.scan(tests).values() for f in files}


# the two files that start a pytest of their own to measure skips: run inside the run-time census they would start it again (this file is its own recursion, measured: 16 minutes
# and growing); each is judged by CI itself, which runs them with ci.yml beside them
MEASURERS = {"test_ci_skip_allowance_v0669.py", pathlib.Path(__file__).name}


def skip_capable_files_outside_the_helper_scan(tests: pathlib.Path) -> List[str]:
    """The test files that hold a skip construct and name no helper variable (the helper scan measures the others), the measuring files themselves aside."""
    covered = helper_scan_files(tests)
    out = []
    for p in sorted(tests.glob("test_*.py")):
        if p.name not in covered and p.name not in MEASURERS and _SKIP_CONSTRUCT.search(p.read_text(encoding="utf-8", errors="replace")):
            out.append(p.name)
    return out


def collection_census(registry: pathlib.Path) -> Dict[str, int]:
    """Module-level skips of every test file, whatever the reason: pytest's collection of the whole tree in CI's posture."""
    return skips_of(_pytest(["tests", "--collect-only"], registry, 900))


def runtime_census(registry: pathlib.Path) -> Dict[str, int]:
    """Skips of the skip-capable files outside the helper scan, run once together in CI's posture."""
    files = [f"tests/{n}" for n in skip_capable_files_outside_the_helper_scan(registry / "tests")]
    return skips_of(_pytest(files, registry, 1800)) if files else {}


def merged(*parts: Dict[str, int]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for part in parts:
        for k, v in part.items():
            out[k] = max(out.get(k, 0), v)       # a module-level skip is seen by both runs: the larger count, never the sum
    return out


_cache: Dict[str, Dict[str, int]] = {}


def _real_measured() -> Dict[str, int]:
    if "m" not in _cache:
        _cache["m"] = merged(collection_census(REGISTRY), runtime_census(REGISTRY))
    return _cache["m"]


# --- the scan of skip constructs, pure ------------------------------------------------------------------------------------------------

def _tree(tmp_path: pathlib.Path) -> pathlib.Path:
    reg = tmp_path / "reg"
    (reg / "tests").mkdir(parents=True)
    (reg / "tests" / "__init__.py").write_text("")
    return reg


def test_the_scan_names_files_with_a_skip_construct_that_the_helper_scan_does_not_cover(tmp_path):
    reg = _tree(tmp_path)
    t = reg / "tests"
    (t / "test_a_binary.py").write_text("import pytest\npytest.skip('needs a binary', allow_module_level=True)\n")
    (t / "test_b_runtime.py").write_text("import pytest\n\ndef test_x():\n    pytest.skip('no daemon')\n")
    (t / "test_c_db.py").write_text("import os, pytest\nURL = os.environ.get('MEMBERSHIP_TEST_DB')\nif not URL:\n    pytest.skip('db', allow_module_level=True)\n")
    (t / "test_d_plain.py").write_text("def test_y():\n    assert True\n")
    assert skip_capable_files_outside_the_helper_scan(t) == ["test_a_binary.py", "test_b_runtime.py"]


def test_the_pure_rule_refuses_an_unlisted_skip_of_any_reason_and_a_larger_count():
    assert problems({"test_a.py": 1}, {"test_a.py": 1, "test_binary.py": 1}, {"test_a.py", "test_binary.py"}) == [
        "FATAL: 1 skip(s) in test_binary.py (allowed 0): name it in ci.yml's ALLOW as test_binary.py:1"]
    assert problems({"test_a.py": 1}, {"test_a.py": 2}, {"test_a.py"})[0].startswith("FATAL: 2 skip(s) in test_a.py (allowed 1)")


def test_the_merge_takes_the_larger_count_of_a_skip_both_runs_see():
    assert merged({"a.py": 1, "b.py": 1}, {"a.py": 1, "c.py": 2}) == {"a.py": 1, "b.py": 1, "c.py": 2}


# --- the instrument sees both doors, on a synthetic tree (the control) -----------------------------------------------------------------

def test_CONTROL_a_module_level_skip_that_names_no_database_variable_is_measured(tmp_path):
    reg = _tree(tmp_path)
    (reg / "tests" / "test_needs_a_binary.py").write_text("import pytest\npytest.skip('needs an opa binary the CI image lacks', allow_module_level=True)\n\ndef test_x():\n    pass\n")
    got = collection_census(reg)
    assert got == {"test_needs_a_binary.py": 1}, got
    assert problems({}, got, {"test_needs_a_binary.py"}) == ["FATAL: 1 skip(s) in test_needs_a_binary.py (allowed 0): name it in ci.yml's ALLOW as test_needs_a_binary.py:1"]


def test_CONTROL_a_run_time_skip_in_a_file_that_names_no_database_variable_is_measured(tmp_path):
    reg = _tree(tmp_path)
    (reg / "tests" / "test_needs_a_repo_file.py").write_text(
        "import pathlib, pytest\n\ndef test_reads_it():\n    if not pathlib.Path('/does/not/exist').exists():\n        pytest.skip('the repo file is not in the CI layout')\n")
    got = runtime_census(reg)
    assert got == {"test_needs_a_repo_file.py": 1}, got
    assert problems({}, got, {"test_needs_a_repo_file.py"})[0].startswith("FATAL: 1 skip(s) in test_needs_a_repo_file.py")


# --- the real tree, against the real allowance ------------------------------------------------------------------------------------------

def test_every_file_of_the_tree_stays_inside_cis_allowance_in_cis_posture():
    if not CI_YML.exists():
        pytest.skip("ci.yml is not beside this tree (the in-image and test-only layouts)")
    allow = parse_allow(CI_YML.read_text(encoding="utf-8"))
    measured = _real_measured()
    assert measured, "no file skipped in CI's posture: the measurement saw nothing (a zero about the probe)"
    got = problems(allow, measured, {p.name for p in HERE.glob("test_*.py")})
    assert not got, "\n".join(got)


def test_CONTROL_the_real_measurement_against_a_copy_of_the_allowance_missing_a_file_the_helper_scan_cannot_see_is_refused():
    """The three module-level skips the V0669 scan never saw: with their ALLOW entry gone, this measurement refuses, naming the file."""
    if not CI_YML.exists():
        pytest.skip("ci.yml is not beside this tree (the in-image and test-only layouts)")
    measured = _real_measured()
    outside = [f for f in measured if f not in {n for n in helper_scan_files(HERE)} and measured[f] > 0]
    assert outside, "every measured skip is one the helper scan already covers: this check adds nothing (a zero about the probe)"
    victim = outside[0]
    allow = parse_allow(CI_YML.read_text(encoding="utf-8"))
    doctored = {f: n for f, n in allow.items() if f != victim}
    got = problems(doctored, measured, {p.name for p in HERE.glob("test_*.py")})
    assert any(victim in g and "FATAL" in g for g in got), got
