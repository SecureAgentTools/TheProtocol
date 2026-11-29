"""V0679 79-TH: the MCP tester reaches its frames over HTTP, never through docker exec.

Measured before, against a frame shaped like production (no Docker socket): the lifecycle sweep listed 0 tools and the federation
suite skipped all 594, because every call to a registry was a docker exec. Here:
  - which commands take the HTTP road (a plain curl call to the registry) and which never do (psql, a file, python, other syntax);
  - the road's address for a registry container, in its order: an explicit map, the registry itself (loopback), the name on a shared
    network, the frame's manifest;
  - the command aimed at that address, through the edge for a console (curl --resolve);
  - exec_in_container: an HTTP call never touches Docker; anything else is refused by name where there is no socket;
  - the federation preflight names each cause as itself: a missing credential, a refused login, an unreachable registry;
  - a sweep that measured nothing reads VACUOUS;
  - end to end: a real curl through the road to a real HTTP server, its answer parsed by the callers' own splitter.
"""
import http.server
import json
import shutil
import threading

import pytest

from agentvault_registry.api_tests import http_road as R
from agentvault_registry.api_tests import multiframe_helpers as H

MARK = H._HTTP_MARKER
CURL = (f"curl -sS -X POST -H 'Content-Type: application/json' -w '\\n{MARK}%{{http_code}}--' "
        "http://localhost:8000/mcp/rpc")
PIPED = f"echo 'eyJhIjoxfQ==' | base64 -d | curl -sS --data-binary @- -w '\\n{MARK}%{{http_code}}--' http://localhost:8000/mcp/rpc"


def quoted(script: str) -> str:
    """The script with its bare registry URL quoted, as the road sends it (a URL already quoted is left as it is)."""
    return R._BARE_URL.sub(lambda m: "'" + m.group(1) + "'", script)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    R._cache.clear()
    R._manifest.update(at=0.0, doc=None)
    monkeypatch.delenv(R.BASES_ENV, raising=False)
    monkeypatch.delenv(R.EDGE_ENV, raising=False)
    yield
    R._cache.clear()


# ── which commands take the road ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("script", [CURL, PIPED, "curl -sS 'http://localhost:8000/health?a=1;b=2'",
                                    "curl -sS -H \"Authorization: Bearer a;b&c\" http://localhost:8000/x"])
def test_a_plain_curl_call_to_the_registry_takes_the_road(script):
    assert R.registry_http_script(["sh", "-c", script]) == quoted(script)


def test_a_bare_query_url_is_quoted_so_the_whole_query_is_sent():
    # through the exec the shell split it at `&`: curl went to the background with `?a=1`, and `b=2` became an assignment
    assert (R.registry_http_script(["sh", "-c", "curl -sS http://localhost:8000/api/x?a=1&b=2"])
            == "curl -sS 'http://localhost:8000/api/x?a=1&b=2'")


def test_output_discarded_to_dev_null_is_allowed():
    s = "curl -sS -X DELETE http://localhost:8000/api/v1/webhooks/7 > /dev/null 2>&1"
    assert R.registry_http_script(["sh", "-c", s]) == "curl -sS -X DELETE 'http://localhost:8000/api/v1/webhooks/7' > /dev/null 2>&1"


@pytest.mark.parametrize("args", [
    ["psql", "-c", "select 1"],
    ["cat", "/var/lib/agent/creds.json"],
    ["sh", "-c", "python -c 'print(1)'"],
    ["sh", "-c", "curl -sS http://example.org/x"],                                    # not this registry
    ["sh", "-c", "curl -sS http://localhost:8000/x; rm -rf /tmp/x"],                   # a second command
    ["sh", "-c", "curl -sS http://localhost:8000/x && echo ok"],
    ["sh", "-c", "curl -sS http://localhost:8000/x & echo ok"],                       # a background job
    ["sh", "-c", "curl -sS http://localhost:8000/x; rm -rf /tmp/x"],                  # quoting never swallows the `;`
    ["sh", "-c", "curl -sS http://localhost:8000/`id`"],
    ["sh", "-c", "curl -sS http://localhost:8000/x > /tmp/out"],                       # a redirection
    ["sh", "-c", "curl -sS http://localhost:8000/$(cat /etc/hostname)"],               # a substitution
    ["sh", "-c", "curl -sS http://localhost:8000/x | sh"],                             # piped into something else
    ["curl", "-sS", "http://localhost:8000/x"],                                        # not the sh -c form the callers use
])
def test_anything_else_never_takes_the_road(args):
    assert R.registry_http_script(args) is None


# ── the address, in its order ─────────────────────────────────────────────────────────────────

MANIFEST = {"self": {"key": "sandbox-alpha", "console_url": "https://sandbox-a.theprotocol.cloud"},
            "peers": [{"key": "sbxalphaop", "name": "sbxalphaop", "console_url": "https://sbxalphaop.op.theprotocol.cloud"},
                      {"key": "sandbox-beta", "console_url": "https://sandbox-b.theprotocol.cloud"}]}


def test_an_explicit_map_wins(monkeypatch):
    monkeypatch.setenv(R.BASES_ENV, json.dumps({"cloud-op-sbxalphaop-registry": "https://x.example/"}))
    monkeypatch.setattr(R, "_resolves", lambda n: True)
    assert R.registry_base("cloud-op-sbxalphaop-registry") == ("https://x.example", R.BASES_ENV)


def test_this_machine_is_told_apart_from_another():
    assert R._is_this_machine("localhost") is True
    assert R._is_this_machine("no-such-registry.invalid") is False


def test_the_registry_the_tester_runs_in_stays_on_loopback_unchanged(monkeypatch):
    monkeypatch.setattr(R, "_is_this_machine", lambda n: n == "this-registry")
    monkeypatch.setattr(R, "_resolves", lambda n: True)
    assert R.registry_base("this-registry")[0] == R.LOCAL
    ran = {}

    class _P:
        returncode, stdout = 0, f"{{}}\n{MARK}200--".encode()

    def _run(argv, **kw):
        ran["argv"] = argv
        return _P()
    monkeypatch.setattr(R.subprocess, "run", _run)
    rc, out, _ms = R.run("this-registry", ["sh", "-c", CURL], 10)
    assert rc == 0 and ran["argv"] == ["sh", "-c", quoted(CURL)], "the command the exec ran (its URL quoted), on loopback"


def test_a_name_on_a_shared_network_is_called_by_name(monkeypatch):
    monkeypatch.setattr(R, "_resolves", lambda n: n == "sbx-beta-registry")
    base, how = R.registry_base("sbx-beta-registry")
    assert base == "http://sbx-beta-registry:8000" and "name" in how


def test_an_operator_on_another_network_is_reached_at_its_console_from_the_manifest(monkeypatch):
    monkeypatch.setattr(R, "_resolves", lambda n: False)
    monkeypatch.setattr(R, "_manifest_doc", lambda: MANIFEST)
    assert R.registry_base("cloud-op-sbxalphaop-registry")[0] == "https://sbxalphaop.op.theprotocol.cloud"


def test_no_road_is_a_sentence_that_names_the_container(monkeypatch):
    monkeypatch.setattr(R, "_resolves", lambda n: False)
    monkeypatch.setattr(R, "_manifest_doc", lambda: MANIFEST)
    base, why = R.registry_base("cloud-op-nowhere-registry")
    assert base is None and "no HTTP road to cloud-op-nowhere-registry" in why and "'nowhere'" in why


def test_the_slug_of_a_container():
    assert R.slug_of("cloud-op-sbxbetaop-registry") == "sbxbetaop"
    assert R.slug_of("sbx-beta-registry") == "sbx-beta"
    assert R.slug_of("plain") == "plain"


# ── the command aimed at that address ─────────────────────────────────────────────────────────

def test_a_registry_by_name_is_called_over_plain_http():
    assert R.rewrite(CURL, "http://sbx-beta-registry:8000", None) == CURL.replace(R.LOCAL, "http://sbx-beta-registry:8000")


def test_a_console_is_reached_through_the_edge_with_its_own_name():
    out = R.rewrite(PIPED, "https://sbxalphaop.op.theprotocol.cloud", "172.16.0.1")
    assert "curl --resolve sbxalphaop.op.theprotocol.cloud:443:172.16.0.1 " in out
    assert "https://sbxalphaop.op.theprotocol.cloud/mcp/rpc" in out and R.LOCAL not in out
    assert out.count("--resolve") == 1 and out.startswith("echo '")


def test_the_edge_is_this_containers_default_route_unless_named(monkeypatch):
    monkeypatch.setattr(R, "default_gateway", lambda: "172.16.0.1")
    assert R.edge_address() == "172.16.0.1"
    monkeypatch.setenv(R.EDGE_ENV, "10.0.0.9")
    assert R.edge_address() == "10.0.0.9"


# ── exec_in_container ────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def no_docker(monkeypatch):
    def _never(*a, **k):
        raise AssertionError("docker exec was asked for an HTTP call")
    monkeypatch.setattr(H, "_exec_retrying", _never)
    monkeypatch.setattr(H, "record_probe", lambda: None)


def test_an_http_call_never_goes_through_docker_exec(no_docker, monkeypatch):
    monkeypatch.setattr(R, "run", lambda name, args, timeout=30: (0, f"{{}}\n{MARK}200--", 12))
    assert H.exec_in_container("this-registry", ["sh", "-c", CURL]) == (0, f"{{}}\n{MARK}200--")
    assert H.last_exec_phases()["road"] == "http" and H.last_exec_phases()["start_ms"] == 12


def test_without_a_socket_anything_else_is_refused_by_name_never_reported_as_success(no_docker, monkeypatch):
    monkeypatch.setattr(R, "docker_socket_present", lambda: False)
    rc, out = H.exec_in_container("cloud-op-sbxalphaop-db", ["psql", "-c", "select 1"])
    assert rc == R.NOT_RUN_RC and "not run" in out and "cloud-op-sbxalphaop-db" in out and "no Docker socket" in out
    rc, out = H.exec_in_container("x", ["sh", "-c", "curl -sS http://localhost:8000/x > /tmp/o"])
    assert rc == R.NOT_RUN_RC and "shell syntax the HTTP road does not run" in out


def test_with_a_socket_anything_else_still_execs(monkeypatch):
    monkeypatch.setattr(R, "docker_socket_present", lambda: True)
    monkeypatch.setattr(H, "record_probe", lambda: None)
    monkeypatch.setattr(H, "_exec_retrying", lambda name, args: (0, f"ran in {name}"))
    assert H.exec_in_container("c-db", ["psql", "-c", "select 1"]) == (0, "ran in c-db")


def test_no_road_to_a_registry_is_a_failure_with_its_sentence(no_docker, monkeypatch):
    monkeypatch.setattr(R, "_resolves", lambda n: False)
    monkeypatch.setattr(R, "_manifest_doc", lambda: None)
    rc, out = H.exec_in_container("cloud-op-gone-registry", ["sh", "-c", CURL])
    assert rc == R.NOT_RUN_RC and "no HTTP road to cloud-op-gone-registry" in out


# ── the preflight names each cause as itself ──────────────────────────────────────────────────

def test_the_preflight_cause_of_each_failure():
    from agentvault_registry.api_tests.federation_suite.rig import MCPError, MissingCredential, _require_secret
    from agentvault_registry.api_tests.federation_suite.runner import preflight_cause
    with pytest.raises(MissingCredential) as e:
        _require_secret("", "API_TEST_FED_ALPHA_PASSWORD", "sandboxalpha")
    assert preflight_cause(e.value) == ("missing_credential", "missing credential: API_TEST_FED_ALPHA_PASSWORD is not set")
    assert preflight_cause(MCPError("sandbox-B", "_login", "401", "bad password")) == ("login_refused", "login refused (HTTP 401)")
    kind, why = preflight_cause(MCPError("sandboxdelta", "_login", "000", "curl: (7) Failed to connect"))
    assert kind == "unreachable" and "Failed to connect" in why
    kind, why = preflight_cause(MCPError("sandboxdelta", "_login", "", "no HTTP road to cloud-op-x-registry: ..."))
    assert kind == "unreachable" and "no HTTP road" in why
    assert preflight_cause(TimeoutError("slow"))[0] == "unreachable"


async def test_the_preflight_line_names_each_registry_and_keeps_the_prefix_the_nightly_reads(monkeypatch, caplog):
    import logging
    from types import SimpleNamespace
    from agentvault_registry.api_tests.federation_suite import runner
    from agentvault_registry.api_tests.federation_suite.rig import MCPError, MissingCredential, SANDBOX_REGISTRIES
    fails = {"sandbox-A": MissingCredential("sandbox-A", "_login", "000", "API_TEST_FED_A_PASSWORD is not set — refusing"),
             "sandbox-B": MCPError("sandbox-B", "_login", "401", "no"),
             "sandboxalpha": MCPError("sandboxalpha", "_login", "000", "curl: (6) Could not resolve host")}

    class _Client:
        def __init__(self, label):
            self.label = label

        async def _ensure_jwt(self):
            if self.label in fails:
                raise fails[self.label]
            return "jwt"

    rig = SimpleNamespace(mcp=lambda label: _Client(label))
    specs = [SimpleNamespace(requires=sorted(set(fails) | {"sandboxdelta"}))]
    assert set(fails) <= set(SANDBOX_REGISTRIES)
    with caplog.at_level(logging.ERROR):
        out = await runner._preflight_credentials(rig, specs)
    line = next(r.getMessage() for r in caplog.records if "credential preflight FAILED" in r.getMessage())
    assert line.startswith("[FederationSuite] credential preflight FAILED: ")
    assert "sandbox-A: missing credential: API_TEST_FED_A_PASSWORD is not set" in line
    assert "sandbox-B: login refused (HTTP 401)" in line and "sandboxalpha: unreachable: curl: (6) Could not resolve host" in line
    summary = out["flow_values"]["summary"]
    assert summary["preflight_causes"] == {"login_refused": 1, "missing_credential": 1, "unreachable": 1}
    assert summary["skip_census"] == {"credential_preflight_failed": 1} and summary["passed"] == 0


# ── a sweep that measured nothing reads VACUOUS ───────────────────────────────────────────────

def test_a_sweep_that_measured_no_tools_or_judged_none_is_vacuous_never_a_pass():
    from agentvault_registry.routers.mcp_tester import vacuity_verdict
    assert vacuity_verdict({"tool_count": 0, "passed": 0, "failed": 0, "skipped": 0}, None, "t").startswith("VACUOUS RUN: the sweep measured 0")
    assert vacuity_verdict({"tool_count": 594, "passed": 0, "failed": 0, "skipped": 594}, "preflight", "t").startswith("VACUOUS RUN: 594")
    assert vacuity_verdict({"tool_count": 10, "passed": 1, "failed": 0, "skipped": 9}, None, "t") is None


# ── end to end: a real curl through the road to a real HTTP server ────────────────────────────

@pytest.mark.skipif(shutil.which("curl") is None, reason="needs curl, as the registry image ships it")
def test_a_real_curl_through_the_road_to_a_real_server(monkeypatch):
    seen = {}

    class _H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["body"] = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            payload = json.dumps({"result": {"tools": [{"name": "a"}, {"name": "b"}]}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv(R.BASES_ENV, json.dumps({"fake-registry": f"http://127.0.0.1:{srv.server_port}"}))
        monkeypatch.setattr(H, "record_probe", lambda: None)
        rc, out = H.exec_in_container("fake-registry", ["sh", "-c", PIPED], 10)
        body, code = H._split_http_body_code(out)
        assert rc == 0 and code == "200" and len(json.loads(body)["result"]["tools"]) == 2
        assert seen["path"] == "/mcp/rpc" and seen["body"] == b'{"a":1}'
        # a bare query URL reaches the server whole (the exec's shell sent only `?a=1`)
        rc, out = H.exec_in_container("fake-registry", ["sh", "-c",
                                      f"curl -sS -X POST -w '\\n{MARK}%{{http_code}}--' http://localhost:8000/q?a=1&b=2&c=3"], 10)
        assert rc == 0 and H._split_http_body_code(out)[1] == "200" and seen["path"] == "/q?a=1&b=2&c=3"
    finally:
        srv.shutdown()
