"""V0683 83-SM: the tester's helper defects 82-SM named, and the callers outside the proof's flows that took a command that
was not run for an answer.

  * query_supply_audit carried the event store's internal key in the argv of a second `python3 -c` (read out of `env` first):
    a docker exec's argv is in the daemon's records and in `ps` inside the container. The script now reads INTERNAL_API_KEY
    from its own environment, in one exec; the key is never in an argv.
  * the fund calls (`curl ... > /dev/null 2>&1`) were read by curl's EXIT CODE, which is 0 for a 403, a 422 or a 500: "5000 AVT"
    was recorded for an agent the treasury had refused. They read the HTTP status now (_fund_agent).
  * force-email-verify's reason text, "the Guild's counterparty developer", carried an apostrophe inside a single-quoted
    `-d '{...}'`: a shell syntax error whose output went to /dev/null, so the throwaway Guild worker was never verified. The
    body travels base64-encoded now (_force_verify_developer).
  * on a registry with no Docker socket exec_in_container answers http_road.NOT_RUN_RC with the reason (no command was run),
    and these callers turned that into a verdict: "supply_summary unreachable", "NEW DRIFT INTRODUCED: baseline=None
    post=None", "BOOTSTRAP TOKEN REUSE NOT BLOCKED", a step HEALTHY as an expected failure ("Kafka may be misconfigured"),
    "frontend dist not rebuilt ... run npm run build-quick". Each says NOT MEASURED with the reason now.

Each test fails on the parent commit (the helpers it names do not exist there, or the old behaviour is asserted against).
"""
from __future__ import annotations

import asyncio
import base64
import http.server
import inspect
import json
import os
import re
import shlex
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests import http_road
from agentvault_registry.api_tests import multiframe_helpers as MH
from agentvault_registry.api_tests.categories.flow_concurrency_safety import test_flow_concurrency_safety as CONC
from agentvault_registry.api_tests.categories.flow_idempotency import test_flow_idempotency as IDEM
from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.categories.flow_supply_audit import test_flow_supply_audit as SUP
from agentvault_registry.api_tests.categories.flow_zkp_frontend import test_flow_zkp_frontend as ZKP

KEY = "es-internal-key-0123456789abcdef"
NOT_RUN = ("not run: `python3 ...` in sbx-es needs docker exec, and this registry holds no Docker socket "
           "(a frame shaped like production); only HTTP calls to a registry take the HTTP road")
MARK = MH._HTTP_MARKER


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def _answer(body: str, code: str) -> str:
    """What `curl -w '\\n<marker>%{http_code}--'` prints."""
    return f"{body}\n{MARK}{code}--"


# ── the supply-audit read: the key stays in the container ────────────────────────────────────────────────────────────────

class _EsHandler(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):                                                  # noqa: N802
        type(self).seen.append((self.path, self.headers.get("X-Internal-Key")))
        ok = self.headers.get("X-Internal-Key") == KEY
        body = json.dumps({"tokens_issued": 1000.0, "total_circulating": 1000.0, "delta": 0.0, "status": "OK"}
                          if ok else {"detail": "bad key"}).encode()
        self.send_response(200 if ok else 403)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a):
        return None


@pytest.fixture
def es_server():
    _EsHandler.seen = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _EsHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def _container_exec(calls, port, key):
    """A docker exec into the event store: `env` lists the container's env; python3 -c runs with that env, its ES at `port`."""
    def fake(name, args, timeout=30):
        calls.append((name, list(args)))
        if list(args) == ["env"]:
            return 0, "PATH=/usr/bin\n" + (f"INTERNAL_API_KEY={key}\n" if key else "")
        assert list(args[:2]) == ["python3", "-c"], f"an exec this fake does not know: {args!r}"
        env = {k: v for k, v in os.environ.items() if k != "INTERNAL_API_KEY"}
        if key:
            env["INTERNAL_API_KEY"] = key
        code = args[2].replace("http://localhost:8200", f"http://127.0.0.1:{port}")
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=30)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    return fake


def test_the_internal_key_is_never_in_an_exec_argv(monkeypatch, es_server):
    calls = []
    monkeypatch.setattr(MH, "exec_in_container", _container_exec(calls, es_server, KEY))
    audit = MH.query_supply_audit("sbx-es")
    assert audit["delta"] == 0.0 and audit["status"] == "OK", audit
    assert _EsHandler.seen == [("/api/v1/projections/supply-audit", KEY)], "the request carried the container's own key"
    assert len(calls) == 1, f"one exec, no env listing first: {[c[1][:2] for c in calls]}"
    for _name, argv in calls:
        assert not any(KEY in part for part in argv), "the key is in an exec argv"


def test_a_container_without_the_key_says_so(monkeypatch, es_server):
    monkeypatch.setattr(MH, "exec_in_container", _container_exec([], es_server, None))
    audit = MH.query_supply_audit("sbx-es")
    assert audit["delta"] is None and "no INTERNAL_API_KEY" in audit["_error"], audit
    assert not audit.get("_not_run"), "a missing key is not a command that was not run"


def test_a_read_that_was_not_run_is_not_a_store_that_is_down(monkeypatch):
    monkeypatch.setattr(MH, "exec_in_container", lambda name, args, timeout=30: (http_road.NOT_RUN_RC, NOT_RUN))
    audit = MH.query_supply_audit("sbx-es")
    assert audit["delta"] is None and audit["_not_run"] is True, audit
    assert audit["_error"].startswith("not measured: ") and "no Docker socket" in audit["_error"], audit
    assert "INTERNAL_API_KEY" not in audit["_error"], "it was read as a missing key before"
    reason = MH.audit_unread_reason(audit)
    assert reason.startswith("NOT MEASURED: the supply audit was not read (") and "no Docker socket" in reason


def test_not_run_reason_tells_a_command_that_was_not_run_from_one_that_ran():
    assert MH.not_run_reason(http_road.NOT_RUN_RC, NOT_RUN) == NOT_RUN
    assert MH.not_run_reason(http_road.NOT_RUN_RC, "") == "the command was not run"
    assert MH.not_run_reason(http_road.NOT_RUN_RC, None) == "the command was not run"
    assert MH.not_run_reason(0, "") is None and MH.not_run_reason(1, "boom") is None
    assert MH.not_run_reason(http_road.TIMEOUT_RC, "slow") is None, "a timeout is a command that ran"
    assert MH.audit_unread_reason({"delta": 0.0}) is None and MH.audit_unread_reason({"delta": 2.5}) is None


def test_the_two_rows_that_read_the_audit_say_not_measured():
    unread = {"tokens_issued": -1.0, "total_circulating": -1.0, "delta": None, "_not_run": True,
              "_error": "not measured: " + NOT_RUN}
    read = {"delta": 0.0, "tokens_issued": 5.0, "total_circulating": 5.0}
    for base, post, which in ((unread, read, "baseline"), (read, unread, "post")):
        err = CONC.audit_race_error(base, post)
        assert err.startswith("NOT MEASURED: the supply audit was not read"), (which, err)
        assert "NEW DRIFT" not in err and "no Docker socket" in err
    assert CONC.audit_race_error(read, {"delta": 3.0}) == "NEW DRIFT INTRODUCED: baseline=0.0 post=3.0"


def test_the_supply_audit_flow_reports_an_unread_baseline_as_not_measured(monkeypatch):
    monkeypatch.setattr(SUP, "get_target", lambda *_a, **_k: SimpleNamespace(a_es_container="sbx-es",
                                                                           a_es_db_container="sbx-es-db"))
    monkeypatch.setattr(SUP, "query_event_count", lambda *_a, **_k: 0)
    monkeypatch.setattr(SUP, "query_supply_audit",
                        lambda *_a, **_k: {"tokens_issued": -1.0, "total_circulating": -1.0, "delta": None,
                                           "_not_run": True, "_error": "not measured: " + NOT_RUN})
    out = asyncio.run(SUP.TestFlowSupplyAudit().test_supply_audit_flow("t"))
    row = out["results"][0]
    assert out["success"] is False and row["healthy"] is False
    assert row["error"].startswith("NOT MEASURED: ") and "unreachable" not in row["error"], row["error"]


# ── the frontend dist check ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_find_that_was_not_run_does_not_send_anyone_to_rebuild_the_dist():
    unrun = ZKP.oracle_marker_error(http_road.NOT_RUN_RC, NOT_RUN)
    assert unrun.startswith("NOT MEASURED: the dist's JS was not searched (") and "no Docker socket" in unrun
    assert "build-quick" not in unrun and "not rebuilt" not in unrun
    ran = ZKP.oracle_marker_error(0, "")
    assert "marker not found" in ran and "npm run build-quick" in ran, "a find that ran and found nothing still says so"


# ── the idempotency flow ─────────────────────────────────────────────────────────────────────────────────────────────────

def _idempotency_exec(not_run):
    """The registry and event store the idempotency flow talks to; each step named in `not_run` answers NOT_RUN_RC."""
    def fake(name, args, timeout=30):
        text = args[2] if len(args) == 3 and list(args[:2]) == ["sh", "-c"] else " ".join(args)
        for step, needle in (("env", "ENV"), ("request-token", "bootstrap/request-token"),
                             ("create2", "idem_create2.json"), ("create1", "idem_create.json"),
                             ("evt2", "idem_evt2.json"), ("evt1", "idem_evt.json")):
            if (list(args) == ["env"] and step == "env") or (step != "env" and needle in text):
                if step in not_run:
                    return http_road.NOT_RUN_RC, NOT_RUN
                return 0, {
                    "env": "INTERNAL_API_KEY=k\n",
                    "request-token": _answer('{"bootstrap_token":"bt"}', "200"),
                    "create1": _answer('{"agent_did":"did:theprotocol:x:1"}', "201"),
                    "create2": _answer('{"detail":"used"}', "410"),
                    "evt1": _answer('{"id":"e1"}', "201"),
                    "evt2": _answer('{"detail":"dup"}', "409"),
                }[step]
        raise AssertionError(f"an exec this fake does not know: {text[:120]!r}")
    return fake


def _run_idempotency(monkeypatch, not_run):
    async def login(*_a, **_k):
        return True, "jwt", ""
    monkeypatch.setattr(IDEM, "get_target", lambda *_a, **_k: SimpleNamespace(
        a_registry_container="sbx-reg", a_es_container="sbx-es", a_es_db_container="sbx-es-db"))
    monkeypatch.setattr(IDEM, "login_admin", login)
    monkeypatch.setattr(IDEM, "exec_in_container", _idempotency_exec(set(not_run)))
    monkeypatch.setattr(IDEM, "run_psql_in_db_container", lambda *_a, **_k: (0, "1"))
    return asyncio.run(IDEM.TestFlowIdempotency().test_idempotency_flow("t"))


def test_idempotency_flow_control_runs_to_the_end_and_is_healthy(monkeypatch):
    out = _run_idempotency(monkeypatch, [])
    assert out["success"] is True, [(r["step"], r["error"]) for r in out["results"] if not r["healthy"]]
    assert len(out["results"]) == 5, [r["name"] for r in out["results"]]


@pytest.mark.parametrize("missing,step", [("request-token", 1), ("create1", 2), ("create2", 3), ("env", 4), ("evt1", 4)])
def test_idempotency_flow_says_not_measured_for_a_command_that_was_not_run(monkeypatch, missing, step):
    out = _run_idempotency(monkeypatch, [missing])
    last = out["results"][-1]
    assert out["success"] is False and last["step"] == step and last["healthy"] is False, last
    assert last["error"].startswith("NOT MEASURED: ") and "no Docker socket" in last["error"], last["error"]
    errors = " | ".join(str(r.get("error")) for r in out["results"])
    for finding in ("BOOTSTRAP TOKEN REUSE", "env var not set", "no bootstrap_token", "http="):
        assert finding not in errors, f"{finding!r} is a finding about the product, and nothing was measured: {errors}"
    assert not any(r.get("expected_failure") for r in out["results"]), "a POST that was not run is no expected failure"


# ── the fund calls and force-email-verify ────────────────────────────────────────────────────────────────────────────────

def _exec_returning(rc, out, seen):
    def fake(name, args, timeout=30):
        seen.append((name, list(args)))
        return rc, out
    return fake


@pytest.mark.parametrize("code", ["401", "403", "422", "500"])
def test_a_refused_fund_is_not_a_funded_agent_whatever_curls_exit_code_is(monkeypatch, code):
    seen = []
    monkeypatch.setattr(F, "exec_in_container", _exec_returning(0, _answer('{"detail":"no"}', code), seen))
    ok, why = asyncio.run(F._fund_agent("sbx-reg", "jwt", "did:theprotocol:x:1", "5000", "phase-3 fund"))
    assert ok is False and why.startswith(f"HTTP {code}: "), why
    assert len(seen) == 1


def test_a_fund_the_treasury_took_is_funded_and_sends_what_was_meant(monkeypatch):
    seen = []
    monkeypatch.setattr(F, "exec_in_container", _exec_returning(0, _answer('{"ok":true}', "200"), seen))
    ok, why = asyncio.run(F._fund_agent("sbx-reg", "the-admin-jwt", "did:theprotocol:x:1", "5000", "phase-3 fund"))
    assert (ok, why) == (True, "HTTP 200")
    (_name, args), = seen
    words = shlex.split(args[2])
    assert "Authorization: Bearer the-admin-jwt" in words
    assert any(w.endswith("/api/v1/teg/treasury/fund-agent") for w in words)
    sent = json.loads(base64.b64decode(re.search(r"echo '([A-Za-z0-9+/=]+)' \| base64 -d", args[2]).group(1)))
    assert sent == {"target_agent_did": "did:theprotocol:x:1", "amount": "5000", "reason": "phase-3 fund"}
    assert http_road.registry_http_script(args) is not None, "the HTTP road takes it, so a frame without a socket measures it"


def test_a_fund_with_no_status_says_what_came_back(monkeypatch):
    monkeypatch.setattr(F, "exec_in_container", _exec_returning(http_road.NOT_RUN_RC, NOT_RUN, []))
    ok, why = asyncio.run(F._fund_agent("sbx-reg", "jwt", "did:theprotocol:x:1", "5000", "r"))
    assert ok is False and why.startswith("no status came back: ") and "no Docker socket" in why, why


GUILD = "phase-3 mcp-tester: the Guild's counterparty developer"


def test_the_old_inline_form_was_a_shell_syntax_error():
    """The control: the command as it used to be written does not parse, so nothing ran and nobody read why."""
    old = ("curl -sS -X POST -H 'Authorization: Bearer j' -H 'Content-Type: application/json' "
           "-d '{\"reason\":\"phase-3 mcp-tester: the Guild's counterparty developer\"}' "
           "http://localhost:8000/api/v1/admin/developers/7/force-email-verify > /dev/null 2>&1")
    with pytest.raises(ValueError):
        shlex.split(old)


def test_force_verify_sends_the_reason_with_its_apostrophe_intact(monkeypatch):
    seen = []
    monkeypatch.setattr(F, "exec_in_container", _exec_returning(0, _answer('{"verified":true}', "200"), seen))
    ok, why = asyncio.run(F._force_verify_developer("sbx-reg", "jwt", "4711", GUILD))
    assert (ok, why) == (True, "HTTP 200")
    (_name, args), = seen
    words = shlex.split(args[2])                                        # the whole command parses
    assert any(w.endswith("/api/v1/admin/developers/4711/force-email-verify") for w in words)
    sent = json.loads(base64.b64decode(re.search(r"echo '([A-Za-z0-9+/=]+)' \| base64 -d", args[2]).group(1)))
    assert sent == {"reason": GUILD} and "Guild's" in sent["reason"]
    assert http_road.registry_http_script(args) is not None


def test_a_refused_force_verify_is_said(monkeypatch):
    monkeypatch.setattr(F, "exec_in_container", _exec_returning(0, _answer('{"detail":"not an admin"}', "403"), []))
    ok, why = asyncio.run(F._force_verify_developer("sbx-reg", "jwt", "4711", GUILD))
    assert ok is False and why.startswith("HTTP 403: ")


def test_no_fund_or_force_verify_call_is_written_by_hand_in_the_lifecycle_flow():
    """The tree guard: a hand-written `curl ... fund-agent > /dev/null` is the shape that read an exit code and swallowed a
    syntax error. The helpers are the way to fund or verify here."""
    src = inspect.getsource(F)
    hand_written = re.findall(r"[^\n]*(?:fund-agent|force-email-verify)[^\n]*/dev/null[^\n]*", src)
    assert not hand_written, hand_written
    assert src.count("await _fund_agent(") >= 4 and src.count("await _force_verify_developer(") >= 1
