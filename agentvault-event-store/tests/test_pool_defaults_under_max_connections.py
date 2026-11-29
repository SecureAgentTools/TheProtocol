"""T16 (Batch B P6-7, 2026-11-20): the event store's pool defaults times its workers stay under 80 % of the database's max_connections.

Measured (sessionlogs2026/MEASURE_2026-11-20_ES_ALERTS.md, 4.7 days to 2026-11-20): each event store runs `uvicorn --workers 2`, its pool defaulted to
40 + 20 overflow a worker, so 80 connections sat idle at rest (74 to 81 read) against max_connections 100, and the alert PostgresProdConnectionsHigh
(80 % of the limit) fired on the steady state. In use: at most about 6 across both workers at 10-15 s scrape resolution. The defaults are 10 + 5 now.
The test reads the two defaults from src/database/connection.py by name (never imports it: the module needs a database URL), so it cannot drift from the code.
RED control: against the tree before this change it reports (40 + 20) x 2 = 120 and a ceiling of 1 worker.
"""
from __future__ import annotations

import ast
import pathlib

CONNECTION = pathlib.Path(__file__).resolve().parents[1] / "src" / "database" / "connection.py"
MAX_CONNECTIONS = 100          # `show max_connections` on eu-es-db and asia-es-db (the postgres default, 2026-11-20)
ALERT_SHARE = 0.8              # PostgresProdConnectionsHigh fires above 80 % of max_connections
WORKERS_AT_THE_STORES = 2      # `docker inspect eu-event-store asia-event-store`: uvicorn ... --workers 2 (the frame template renders {{WORKERS_ES}})
MEASURED_IN_USE_PEAK = 6       # active + idle in transaction, both workers, 4.7 days at scrape resolution


def _default(name: str) -> int:
    for node in ast.walk(ast.parse(CONNECTION.read_text())):
        if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "getenv" and node.args
                and isinstance(node.args[0], ast.Constant) and node.args[0].value == name):
            return int(node.args[1].value)
    raise AssertionError(f"{name} has no os.getenv default in {CONNECTION}")


def _per_worker() -> int:
    return _default("DB_POOL_SIZE") + _default("DB_MAX_OVERFLOW")


def test_pool_defaults_are_the_measured_sizing():
    assert (_default("DB_POOL_SIZE"), _default("DB_MAX_OVERFLOW")) == (10, 5)


def test_pool_times_workers_stays_under_the_alert_line():
    held = _per_worker() * WORKERS_AT_THE_STORES
    assert held <= ALERT_SHARE * MAX_CONNECTIONS, f"({_default('DB_POOL_SIZE')} + {_default('DB_MAX_OVERFLOW')}) x {WORKERS_AT_THE_STORES} = {held}"


def test_the_defaults_leave_room_for_more_workers_than_the_stores_run():
    ceiling = int(ALERT_SHARE * MAX_CONNECTIONS // _per_worker())
    assert ceiling >= 4, f"a frame may run up to {ceiling} workers before the alert line"


def test_the_pool_still_covers_the_measured_peak():
    assert _default("DB_POOL_SIZE") * WORKERS_AT_THE_STORES >= MEASURED_IN_USE_PEAK
