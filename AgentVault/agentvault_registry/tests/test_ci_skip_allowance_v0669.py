"""V0669 T3 (order gwo_19e42d05; design DESIGN_2026-11-20_B_P6_SMALL_FIXES.md item 2; gwo_7f47aae2): CI's skip allowance is checked by the whole suite.

The registry's CI fails a skip against one literal, `ALLOW="file:count ..."` in .forgejo/workflows/ci.yml (it totals the run's SKIPPED lines per file). A worker's clean
whole-suite run cannot see that literal, so a test that needs a real database (its *_TEST_DB variable) or a file the CI layout does not carry went green on the worker's
box and RED in CI, twice on 11-17. This test runs every test file that names one of the helper's *_TEST_DB variables, in a subprocess with ALL of them unset (CI's
posture), totals its SKIPPED lines per file exactly as ci.yml does (an awk over `-rs`), and compares the totals with the literal it reads from ci.yml. It names the
file and the count. It also fails on an ALLOW entry that names a file which no longer exists.

The decision is pure (`problems`): a doctored copy of the allowance (an entry missing, or too small) is judged without running anything; the run is measured once.
Where ci.yml is not beside this tree (the in-image run, a test-only layout) the measured check skips with its named reason; the pure checks always run.
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
import re
import subprocess
import sys
from typing import Dict, List, Optional

import pytest

HERE = pathlib.Path(__file__).resolve().parent
REGISTRY = HERE.parent
CI_YML = REGISTRY.parent / ".forgejo" / "workflows" / "ci.yml"
_SPEC = importlib.util.spec_from_file_location("_test_databases", REGISTRY / "scripts" / "test_databases.py")
_DB = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_DB)

_ALLOW_LINE = re.compile(r'^\s*ALLOW="([^"]*)"', re.M)
_SKIPPED = re.compile(r"^SKIPPED \[(\d+)\] tests/([^:\s]+):", re.M)
# The limit for one file's run, to be raised with the longest file (test_ci_skip_rule_every_file_v0671.py): it runs a collection and then the files, each under a limit
# of its own.
PER_FILE_LIMIT_S = 2700


def parse_allow(ci_text: str) -> Dict[str, int]:
    """{file: allowed skips} from the ALLOW literal of the registry unit-test step."""
    hits = _ALLOW_LINE.findall(ci_text)
    assert len(hits) == 1, f"want one ALLOW literal in ci.yml, found {len(hits)}"
    out: Dict[str, int] = {}
    for e in hits[0].split():
        f, _, n = e.rpartition(":")
        out[f] = int(n)
    return out


def skips_of(log: str) -> Dict[str, int]:
    """The per-file totals of a `pytest -rs` log, as the awk in ci.yml sums them."""
    out: Dict[str, int] = {}
    for n, f in _SKIPPED.findall(log):
        out[f] = out.get(f, 0) + int(n)
    return out


def problems(allow: Dict[str, int], measured: Dict[str, int], existing: set) -> List[str]:
    """What CI would refuse: a file that skips more than its allowance (or has none), and an allowance naming a file that is gone."""
    out = [f"FATAL: {n} skip(s) in {f} (allowed {allow.get(f, 0)}): name it in ci.yml's ALLOW as {f}:{n}"
           for f, n in sorted(measured.items()) if n > allow.get(f, 0)]
    out += [f"STALE: ALLOW names {f}, which is not a file of this tree: remove the entry" for f in sorted(allow) if f not in existing]
    return out


def files_naming_a_db_variable() -> List[str]:
    found = _DB.scan(HERE)
    return sorted({f for files in found.values() for f in files})


def measure() -> Dict[str, int]:
    """Run each such file alone, CI's posture: every helper variable unset. One subprocess per file, the SKIPPED lines summed per file."""
    env = {k: v for k, v in os.environ.items() if k not in _DB.KNOWN}
    out: Dict[str, int] = {}
    for f in files_naming_a_db_variable():
        r = subprocess.run([sys.executable, "-m", "pytest", f"tests/{f}", "-q", "-rs", "-p", "no:cacheprovider", "-o", "asyncio_mode=auto", "--no-cov"],
                           cwd=REGISTRY, env=env, capture_output=True, text=True, timeout=PER_FILE_LIMIT_S)
        for k, v in skips_of(r.stdout + r.stderr).items():
            out[k] = out.get(k, 0) + v
    return out


_cache: Dict[str, Dict[str, int]] = {}


def _measured() -> Dict[str, int]:
    if "m" not in _cache:
        _cache["m"] = measure()
    return _cache["m"]


# --- the decision, pure -----------------------------------------------------------------------------------------------------------

def test_an_allowance_missing_an_entry_is_refused_naming_the_file_and_the_count():
    allow = {"test_a_db.py": 1, "test_b_db.py": 2}
    assert problems(allow, {"test_a_db.py": 1, "test_b_db.py": 2}, {"test_a_db.py", "test_b_db.py"}) == []
    p = problems({"test_a_db.py": 1}, {"test_a_db.py": 1, "test_b_db.py": 2}, {"test_a_db.py", "test_b_db.py"})
    assert p == ["FATAL: 2 skip(s) in test_b_db.py (allowed 0): name it in ci.yml's ALLOW as test_b_db.py:2"]


def test_an_allowance_too_small_is_refused_and_a_larger_one_is_not():
    assert problems({"test_a_db.py": 1}, {"test_a_db.py": 2}, {"test_a_db.py"}) == ["FATAL: 2 skip(s) in test_a_db.py (allowed 1): name it in ci.yml's ALLOW as test_a_db.py:2"]
    assert problems({"test_a_db.py": 3}, {"test_a_db.py": 2}, {"test_a_db.py"}) == []      # headroom is not a finding (a stale count is read by hand)


def test_an_allowance_naming_a_file_that_is_gone_is_refused():
    assert problems({"test_gone.py": 1}, {}, {"test_a_db.py"}) == ["STALE: ALLOW names test_gone.py, which is not a file of this tree: remove the entry"]


def test_the_log_is_totalled_per_file_the_way_ci_totals_it():
    log = ("SKIPPED [1] tests/test_a.py:12: needs a database\nSKIPPED [2] tests/test_a.py:40: needs a database\nSKIPPED [1] tests/test_b.py:3: x\n"
           "SKIPPED [1] other/test_c.py:3: not under tests/\n")
    assert skips_of(log) == {"test_a.py": 3, "test_b.py": 1}


def test_the_real_allowance_parses_and_names_files_that_exist():
    if not CI_YML.exists():
        pytest.skip("ci.yml is not beside this tree (the in-image and test-only layouts)")
    allow = parse_allow(CI_YML.read_text(encoding="utf-8"))
    assert len(allow) >= 40
    assert not [f for f in allow if not (HERE / f).exists()], "ALLOW names a file of no tree"


def test_the_helper_scan_finds_the_files_the_design_names():
    names = files_naming_a_db_variable()
    for f in ("test_code_distributions_v0666_db.py", "test_content_changes_v0667_db.py"):
        assert f in names or any(f.split("_v06")[0] in n for n in names), f
    assert len(names) >= 8


def test_the_limit_for_one_file_is_not_below_what_the_longest_file_allows_itself():
    """measure() runs that file like any other. A limit below its own two ends the gate red by time, saying nothing about skips (V0688's build, at load 20 to 24)."""
    text = (HERE / "test_ci_skip_rule_every_file_v0671.py").read_text(encoding="utf-8")
    inner = [int(s) for s in re.findall(r"_pytest\(.*, registry, (\d+)\)", text)]
    assert len(inner) == 2, inner   # the collection and the run
    assert PER_FILE_LIMIT_S >= sum(inner), (PER_FILE_LIMIT_S, inner)


# --- the measurement, against the real allowance ---------------------------------------------------------------------------------

def test_every_file_naming_a_db_variable_stays_inside_cis_allowance_when_its_variables_are_unset():
    if not CI_YML.exists():
        pytest.skip("ci.yml is not beside this tree (the in-image and test-only layouts)")
    allow = parse_allow(CI_YML.read_text(encoding="utf-8"))
    existing = {p.name for p in HERE.glob("test_*.py")}
    got = problems(allow, _measured(), existing)
    assert not got, "\n".join(got)


def test_control_the_same_measurement_against_a_copy_of_ci_yml_missing_one_entry_is_refused():
    """RED today for a worker who adds a *_db test and forgets ci.yml: the measured skips of one real file against its allowance deleted."""
    if not CI_YML.exists():
        pytest.skip("ci.yml is not beside this tree (the in-image and test-only layouts)")
    measured = {f: n for f, n in _measured().items() if n > 0}
    assert measured, "no file skipped with its variables unset: the measurement saw nothing (a zero about the probe)"
    victim = sorted(measured)[0]
    allow = parse_allow(CI_YML.read_text(encoding="utf-8"))
    doctored = {f: n for f, n in allow.items() if f != victim}
    got = problems(doctored, _measured(), {p.name for p in HERE.glob("test_*.py")})
    assert any(victim in g and "FATAL" in g for g in got), got
