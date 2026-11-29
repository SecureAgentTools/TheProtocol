"""V0677 77-F5 (order gwo_8ad77d76aa45360fdfdb296d): the test-database helper's Postgres has room in its lock table for pytest-xdist.

With 8 xdist workers on one throwaway server, the real-Postgres tests' schema drops and creates ran at once, each locking a few thousand
objects in one transaction, and the default lock table (max_locks_per_transaction 64 x max_connections 400) ran out: 19 errors, every one
`asyncpg.exceptions.OutOfMemoryError: out of shared memory` (the whole suite on the V0676 cut, 2026-11-25). up() now starts the server
with max_locks_per_transaction=512."""
from __future__ import annotations

import importlib.util
import pathlib
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location("test_databases", pathlib.Path(__file__).resolve().parents[1] / "scripts" / "test_databases.py")
td = importlib.util.module_from_spec(spec)
spec.loader.exec_module(td)


def test_the_server_starts_with_a_lock_table_big_enough_for_xdist(tmp_path):
    seen = []

    def docker(argv, **kw):
        seen.append(argv)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    td.up(2, "suite-db-test", tmp_path / "dbenv", docker=docker, sleep=lambda s: None, attempts=1)
    run = next(a for a in seen if a[:2] == ["docker", "run"])
    settings = {run[i + 1].split("=", 1)[0]: run[i + 1].split("=", 1)[1] for i, x in enumerate(run) if x == "-c" and "=" in run[i + 1]}
    assert int(settings["max_locks_per_transaction"]) >= 256
    assert settings["max_connections"] == "400" and settings["fsync"] == "off"
