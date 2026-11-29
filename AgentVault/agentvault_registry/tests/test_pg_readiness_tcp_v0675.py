"""V0675: a throwaway Postgres is ready when it answers on TCP, never on its socket alone.

The postgres image initialises its cluster under a TEMPORARY server that listens on the unix socket only (listen_addresses ''), then stops it and
starts the real one. A pg_isready over the socket answers that temporary server about a second after `docker run`, so a wait that ends on that
answer and asks again at once can land in the restart and read "no response". The image-build job failed exactly so in 7 of its last 10 runs on
2026-11-24 ("FATAL: throwaway postgres never came up"), every time after all of its registry tests had passed. Over TCP (-h 127.0.0.1) only the
real server answers. The two waits that start such a server: the CI workflow's image-build step, and the whole-suite helper
(scripts/test_databases.py, which slept a second to let the restart settle, the same race narrowed).

Red before: both ask the socket.
"""
from __future__ import annotations

import importlib.util
import pathlib
import re
import subprocess

HERE = pathlib.Path(__file__).resolve().parent


def _root() -> pathlib.Path:
    """The directory holding `.forgejo`: a checkout (<repo>/agentvault_registry/tests) or CI's staged layout (/w/tests, `.forgejo` beside it)."""
    for base in (HERE.parent.parent, HERE.parent):
        if (base / ".forgejo" / "workflows" / "ci.yml").exists():
            return base
    return HERE.parent.parent


CI_YML = _root() / ".forgejo" / "workflows" / "ci.yml"
HELPER = HERE.parent / "scripts" / "test_databases.py"
TCP = re.compile(r"\bpg_isready\b.*\s-h\s+127\.0\.0\.1\b")


def test_every_pg_isready_the_ci_workflow_runs_asks_tcp():
    calls = [ln.strip() for ln in CI_YML.read_text(encoding="utf-8").splitlines()
             if "pg_isready" in ln and not ln.strip().startswith("#")]
    assert calls, "the image-build step's readiness wait is gone: this test no longer measures it"
    assert all(TCP.search(c) for c in calls), [c for c in calls if not TCP.search(c)]


class _Docker:
    """Answers every call with success and records it."""

    def __init__(self):
        self.calls = []

    def __call__(self, args, **kw):
        self.calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")


def test_the_whole_suite_helper_waits_for_the_server_on_tcp(tmp_path):
    spec = importlib.util.spec_from_file_location("test_databases", HELPER)
    h = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(h)
    d = _Docker()
    h.up(sets=1, name="tdb-tcp", outdir=tmp_path, docker=d, sleep=lambda s: None)
    waits = [c for c in d.calls if "pg_isready" in c]
    assert waits, "the helper no longer waits for the server: this test no longer measures it"
    for c in waits:
        assert "-h" in c and c[c.index("-h") + 1] == "127.0.0.1", c
