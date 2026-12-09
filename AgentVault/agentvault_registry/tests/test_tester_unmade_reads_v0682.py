"""V0682 82-SM: in the two flows the full proof runs (the MCP lifecycle sweep and the federation suite), a read the tester
could not make is said as such, never taken for an answer.

On a registry with no Docker socket (a frame shaped like production) a command that is not a plain HTTP call to the
registry is not run: multiframe_helpers.exec_in_container answers http_road.NOT_RUN_RC with the reason. Callers that
read that answer as a value, or that asked docker directly:

  * _http_get_b64_in_target (a file's bytes, inside the target): its two curls joined by `;` are no HTTP road call, so it
    was never made; the icon check took that for "serves nothing readable" (a BUG-FIND) and the downloads check dropped
    the reason. The registry the tester runs in is read in this process now; any other target says why it is not read.
  * the orphan sweep (_snapshot_row_counts): every count failed (no socket; or psql run in the registry container, the
    database container derived from the retired sandbox's names), each table read -1, and the sweep reported
    orphans_by_table {} and orphan_table_count 0. It says it was not measured now, with the reason.
  * the federation rig's container_exists_and_runs: docker not askable read as "does not exist" (the nightly's seven
    card-lifecycle rows named two running containers absent). It answers (None, None) and the precondition says the
    state could not be read.

RED on the cut: the byte read answers ('', <refusal>) on this registry with no socket; the sweep has no _orphan_summary;
the rig answers (False, False).
"""
from __future__ import annotations

import asyncio
import base64
import http.server
import inspect
import subprocess
import threading
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests import http_road
from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.federation_suite import rig
from agentvault_registry.api_tests.federation_suite.tests import test_agent_card_lifecycle as CARDS

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
NOT_RUN = "not run: `psql ...` in agentvault_registry_db_test needs docker exec, and this registry holds no Docker socket"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):                                                  # noqa: N802
        if self.path == "/static/registry-cards/x/icon.png":
            code, body, extra = 200, PNG, {}
        elif self.path == "/moved":
            code, body, extra = 302, b"", {"Location": "/static/registry-cards/x/icon.png"}
        else:
            code, body, extra = 404, b'{"detail":"Not Found"}', {}
        self.send_response(code)
        for k, v in extra.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a):
        return None


@pytest.fixture
def this_registry(monkeypatch):
    """A registry with no Docker socket whose own loopback is a local server; exec must not be reached."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(http_road, "LOCAL", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setattr(http_road, "docker_socket_present", lambda: False)
    monkeypatch.setattr(http_road, "registry_base", lambda c: ((http_road.LOCAL, "the registry the tester runs in")
                                                            if c == "pair-a-registry" else
                                                            ("https://sbx-beta.theprotocol.cloud", "the manifest's console")))

    def no_exec(*_a, **_k):
        raise AssertionError("no docker exec on a registry without a Docker socket")
    monkeypatch.setattr(F, "exec_in_container", no_exec)
    yield
    srv.shutdown()


def _b64(container, path):
    return asyncio.run(F._http_get_b64_in_target(container, path, timeout=5))


def test_the_registry_the_tester_runs_in_is_read_in_process(this_registry):
    assert _b64("pair-a-registry", "/static/registry-cards/x/icon.png") == ("200", base64.b64encode(PNG).decode())
    code, body = _b64("pair-a-registry", "/nope")
    assert code == "404" and base64.b64decode(body) == b'{"detail":"Not Found"}'
    assert _b64("pair-a-registry", "/moved")[0] == "302", "a redirect is the answer, as curl without -L gives it"


def test_another_target_is_not_read_and_the_answer_says_why(this_registry):
    code, why = _b64("sbx-beta-registry", "/static/registry-cards/x/icon.png")
    assert code == ""
    assert "holds no Docker socket" in why and "sbx-beta-registry" in why and "the manifest's console" in why


def test_with_a_socket_the_read_is_made_inside_the_target(monkeypatch):
    monkeypatch.setattr(http_road, "docker_socket_present", lambda: True)
    seen = []

    def fake_exec(container, args, timeout):
        seen.append((container, args[0], args[1]))
        return 0, "QUJD\n--HTTP_CODE=200--"
    monkeypatch.setattr(F, "exec_in_container", fake_exec)
    assert _b64("pair-a-registry", "/static/x.png") == ("200", "QUJD")
    assert seen == [("pair-a-registry", "sh", "-c")]


# ── the orphan sweep ──────────────────────────────────────────────────────────────────────────────────────────────────
def _counts(monkeypatch, rc, out):
    monkeypatch.setattr(F, "exec_in_container", lambda c, args, timeout: (rc, out))
    return asyncio.run(F._snapshot_row_counts("agentvault_registry_db_test"))


def test_a_count_that_was_not_made_keeps_its_reason(monkeypatch):
    snap, why = _counts(monkeypatch, http_road.NOT_RUN_RC, NOT_RUN)
    assert set(snap.values()) == {-1} and why == NOT_RUN
    snap, why = _counts(monkeypatch, 2, "psql: error: connection to server failed")
    assert set(snap.values()) == {-1} and why == "psql in agentvault_registry_db_test exited 2"
    full = "\n".join(f"{t}|{i}" for i, t in enumerate(F._ORPHAN_TRACKED_TABLES))
    snap, why = _counts(monkeypatch, 0, full)
    assert why == "" and snap == {t: i for i, t in enumerate(F._ORPHAN_TRACKED_TABLES)}


def test_a_sweep_that_could_not_count_claims_no_orphan_count():
    tables = F._ORPHAN_TRACKED_TABLES
    unread = {t: -1 for t in tables}
    s = F._orphan_summary(unread, unread, NOT_RUN)
    assert s["orphans_by_table"] is None and s["orphan_table_count"] is None
    assert s["orphan_sweep_not_measured"].startswith(NOT_RUN) and f"{len(tables)} of {len(tables)}" in s["orphan_sweep_not_measured"]
    assert F._orphan_summary({}, {}, "")["orphan_table_count"] is None
    before = {t: 1 for t in tables}
    after = dict(before, agents=4)
    assert F._orphan_summary(before, after, "") == {"orphans_by_table": {"agents": 3}, "orphan_table_count": 1,
                                                     "orphan_sweep_not_measured": None}


def test_the_sweep_counts_only_in_a_database_container_it_knows():
    assert F._orphan_db_container("agentvault_registry_test_b") == ("agentvault_registry_db_test_b", "")
    db, why = F._orphan_db_container("sbx-alpha-registry")
    assert db is None and "not known" in why and "sbx-alpha-registry" in why


def test_the_flow_reports_the_sweep_through_its_summary():
    src = inspect.getsource(F)
    assert "**_orphans," in src and "_orphan_summary(orphan_baseline, orphan_final, _orphan_why)" in src
    assert '"orphan_table_count": sum(1 for v in orphan_deltas' not in src


# ── the federation rig's container check ────────────────────────────────────────────────────────────────────────────
def _inspect(monkeypatch, socket, rc=0, out="", err=""):
    monkeypatch.setattr(http_road, "docker_socket_present", lambda: socket)
    calls = []

    def fake_run(args, **_k):
        calls.append(args)
        return SimpleNamespace(returncode=rc, stdout=out, stderr=err)
    monkeypatch.setattr(subprocess, "run", fake_run)
    return rig.container_exists_and_runs("sbx-alpha-fed-test-agent"), calls


def test_docker_not_askable_is_not_a_container_that_does_not_exist(monkeypatch):
    assert _inspect(monkeypatch, False) == ((None, None), [])
    got, _ = _inspect(monkeypatch, True, rc=1, err="permission denied while trying to connect to the Docker daemon socket")
    assert got == (None, None)
    assert _inspect(monkeypatch, True, rc=1, err="Error: No such object: sbx-alpha-fed-test-agent")[0] == (False, False)
    assert _inspect(monkeypatch, True, rc=0, out="true\n")[0] == (True, True)
    assert _inspect(monkeypatch, True, rc=0, out="false\n")[0] == (True, False)


@pytest.mark.parametrize("check", [rig.require_running_container, CARDS._require_fed_agent],
                         ids=["require_running_container", "card_lifecycle"])
def test_the_precondition_says_the_state_could_not_be_read(monkeypatch, check):
    monkeypatch.setattr(http_road, "docker_socket_present", lambda: False)
    with pytest.raises(rig.PreconditionUnmet) as e:
        check("sbx-alpha-fed-test-agent")
    assert "could not be read" in str(e.value) and "holds no Docker socket" in str(e.value)
    assert "does not exist" not in str(e.value)
