"""V0686 86-PJ point 3 (order gwo_1c4a4be14e79e860e5ba6288): a test cannot leave `core/mtls_auth`'s state behind for the next one.

The whole run of 2026-12-15 failed two files and passed each alone: tests/test_registry_proxy_trust.py (its positive control) and
tests/test_cert_chain_verification.py (its accepted-certificate control). Both ask `get_client_spiffe_id` to accept a good
certificate, and the worker's issuer binding refused it: "Client certificate is not signed by a CA of its own trust domain".
The state came from tests/test_partner_binding_holds_v0685_db.py (real Postgres, so it ran in the whole run and is skipped
without a database): it armed the worker and read two trust domains into the holds, and then put the names back in a `finally`
with `monkeypatch.setattr`, which puts back the value the name had when IT first set it: the armed one. Every test that ran
next in that worker met an armed binding with two holds.

Here, in fresh interpreters (a process of its own per run, so nothing of this session's state is involved):
  * the order, written down as two files: a leaker that arms the worker the way that test did, then the two real victims by node id;
    WITHOUT the reset (--noconftest) the victims fail; WITH tests/conftest.py they pass. The leaker passes in both: it is the
    cause, not a failure;
  * the same for a worker that first imported the module INSIDE the leaking test;
  * a restore also puts back a container the test replaced (a new dict under the old name).
"""
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

_REGISTRY = Path(__file__).resolve().parents[1]
_SRC = _REGISTRY / "src"

VICTIMS = [
    "tests/test_cert_chain_verification.py::test_get_client_spiffe_id_ACCEPTS_a_properly_chained_header_certificate",
    "tests/test_registry_proxy_trust.py::test_positive_control_a_vouched_certificate_authenticates",
]

LEAKER = textwrap.dedent('''
    from agentvault_registry.core import mtls_auth as ma


    def test_a_leaker_that_arms_the_worker_and_restores_the_wrong_values(monkeypatch):
        ma.arm_binding_holds()
        ma._BINDING_HOLDS = frozenset({"partner.example.org"})        # what the forced read put there
        monkeypatch.setattr(ma, "_BINDING_ARMED", False)              # recorded AFTER the change: undo puts back True
        monkeypatch.setattr(ma, "_BINDING_HOLDS", frozenset())        # and these holds
        assert ma._BINDING_ARMED is False
''')

FIRST_IMPORT = textwrap.dedent('''
    def test_a_leaker_that_is_the_first_to_import_the_module(monkeypatch):
        from agentvault_registry.core import mtls_auth as ma
        ma.arm_binding_holds()
        ma._BINDING_HOLDS = frozenset({"partner.example.org"})
        ma._BINDING_READ_STARTED = 1.0
        monkeypatch.setattr(ma, "_BINDING_ARMED", False)


    def test_the_next_test_meets_a_worker_as_it_was_born():
        from agentvault_registry.core import mtls_auth as ma
        assert ma._BINDING_ARMED is False and ma._BINDING_HOLDS == frozenset() and ma._BINDING_READ_STARTED == 0.0
        assert ma.binding_on() is False
''')

REPLACED = textwrap.dedent('''
    from agentvault_registry.core import mtls_auth as ma
    ORIGINAL_WARNED = ma._BINDING_WARNED


    def test_a_test_that_replaces_a_container_and_fills_it():
        ma._BINDING_WARNED = {"read": 5.0}
        ma._BUNDLE_CACHE["key"] = ("stale",)


    def test_the_next_test_meets_the_container_it_always_had():
        assert ma._BINDING_WARNED is ORIGINAL_WARNED and ma._BINDING_WARNED == {}
        assert "key" not in ma._BUNDLE_CACHE or ma._BUNDLE_CACHE["key"] != ("stale",)
''')


def _run(tmp_path, files, *, with_reset, extra=()):
    # an ini of its own: CI runs the suite from a staged folder (/w) that carries no pyproject.toml, and the options this run needs are given below
    ini = tmp_path / "pytest.ini"
    ini.write_text("[pytest]\n")
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "PYTHONPATH": str(_SRC), "PYTHONDONTWRITEBYTECODE": "1",
           "DATABASE_URL": "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci", "API_KEY_SECRET": "ci-dummy-secret"}
    args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts=", "-o", "asyncio_mode=auto",
            "-p", "pytest_asyncio", "--noconftest", "--rootdir", str(_REGISTRY), "-c", str(ini)]
    if with_reset:
        args += ["-p", "tests.conftest"]
    args += [str(f) for f in files] + list(extra)
    return subprocess.run(args, cwd=_REGISTRY, env=env, capture_output=True, text=True, timeout=300)


def _file(tmp_path, name, body):
    p = tmp_path / name
    p.write_text(body)
    return p


def _summary(r):
    return (r.stdout.strip().splitlines() or [""])[-1]


def test_without_the_reset_the_two_real_victims_fail_after_the_leaker(tmp_path):
    leaker = _file(tmp_path, "test_aa_leaker.py", LEAKER)
    r = _run(tmp_path, [leaker], with_reset=False, extra=VICTIMS)
    assert "2 failed, 1 passed" in _summary(r), r.stdout[-1500:]
    assert "Client certificate is not signed by a CA of its own trust domain" in r.stdout


def test_with_the_reset_the_leaker_cannot_reach_them(tmp_path):
    leaker = _file(tmp_path, "test_aa_leaker.py", LEAKER)
    r = _run(tmp_path, [leaker], with_reset=True, extra=VICTIMS)
    assert "3 passed" in _summary(r), r.stdout[-1500:]


def test_the_victims_pass_alone_without_any_reset(tmp_path):
    """The control the order asked for: the victims are not wrong, the order is."""
    r = _run(tmp_path, [], with_reset=False, extra=VICTIMS)
    assert "2 passed" in _summary(r), r.stdout[-1500:]


def test_a_module_first_imported_inside_the_leaking_test_is_put_back_to_its_born_values(tmp_path):
    f = _file(tmp_path, "test_first_import.py", FIRST_IMPORT)
    red = _run(tmp_path, [f], with_reset=False)
    assert "1 failed, 1 passed" in _summary(red), red.stdout[-1200:]
    green = _run(tmp_path, [f], with_reset=True)
    assert "2 passed" in _summary(green), green.stdout[-1200:]


def test_a_replaced_container_and_a_filled_cache_are_put_back(tmp_path):
    f = _file(tmp_path, "test_replaced.py", REPLACED)
    red = _run(tmp_path, [f], with_reset=False)
    assert "1 failed, 1 passed" in _summary(red), red.stdout[-1200:]
    green = _run(tmp_path, [f], with_reset=True)
    assert "2 passed" in _summary(green), green.stdout[-1200:]


def test_the_db_test_no_longer_arms_before_it_records_the_clean_values():
    """The cause, held where it was: the clean values are recorded BEFORE the arming (a source test: the file needs a database)."""
    src = (Path(__file__).parent / "test_partner_binding_holds_v0685_db.py").read_text()
    body = src.split("ma.arm_binding_holds()")[0].rsplit("assert sorted(await ma._fetch_binding_holds())", 1)[1]
    for name in ("_BINDING_ARMED", "_BINDING_HOLDS", "_BINDING_READ_STARTED", "_BINDING_LAST_TRY"):
        assert f'monkeypatch.setattr(ma, "{name}"' in body, name
    assert "finally:\n        monkeypatch.setattr(ma" not in src
