"""CB-291 (V0666 docs package batch B, gwo_5bcba82979b2b8864c059230, session-tester): the remote audit post reaches its
parent the way every other licence-carrying call of the CLI does.

The CLI dialled the parent's public console (CENTRAL_REGISTRY_URL / MAINFRAME_PROXY_URL) with the licence alone, and
every frame built from the template clears X-Federation-License on its console vhost. CB-228, CB-289 and SEC-08 moved
`license verify`, `sync`, `license rotate`, `spire enroll` and `spire revoke` to tp_operator.parent_call (inside the
operator's registry, on the parent's federation lane with its certificate); the remote audit post
(audit_remote.emit_remote_audit, POST /api/v1/federation/cli-audit) still used http_client.FederationClient against the
console, so with TP_OPERATOR_REMOTE_AUDIT on every record was refused there and swallowed, never delivered. Now it goes
through parent_call too; it stays best-effort (a failure never reaches the command) and off by default.
Red on master df3777b3.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tp_operator import audit_remote, http_client, parent_call  # noqa: E402

CTX = SimpleNamespace(name="op-test", federation_license="tp_fed_" + "x" * 40, mainframe_url="https://console.example")


def _record(monkeypatch):
    calls = []

    def fake_call_parent(ctx, method, console_path, lane_path, **kw):
        calls.append((method, console_path, lane_path, kw))
        return {"status": 200, "lane": "federation", "body": {"ok": True}}

    def no_console(*a, **k):
        raise AssertionError("the remote audit dialled the parent's console with the licence alone")
    monkeypatch.setattr(parent_call, "call_parent", fake_call_parent)
    monkeypatch.setattr(http_client, "FederationClient", no_console)
    return calls


def test_the_audit_post_goes_through_the_operators_registry_on_the_lane(monkeypatch):
    calls = _record(monkeypatch)
    monkeypatch.setenv("TP_OPERATOR_REMOTE_AUDIT", "true")
    audit_remote.emit_remote_audit(CTX, "restart", 0, 12.5, extra={"service": "registry", "admin_password": "never"})
    assert len(calls) == 1, calls
    method, console_path, lane_path, kw = calls[0]
    assert (method, console_path, lane_path) == ("POST", "/api/v1/federation/cli-audit", "/api/v1/federation/cli-audit")
    body = kw["json_body"]
    assert body["action"] == "restart" and body["exit_code"] == 0 and body["extra"] == {"service": "registry"}
    assert kw["timeout"] <= 10


def test_a_failure_never_reaches_the_command(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("docker is not here")
    monkeypatch.setattr(parent_call, "call_parent", boom)
    monkeypatch.setenv("TP_OPERATOR_REMOTE_AUDIT", "true")
    audit_remote.emit_remote_audit(CTX, "restart", 0, 1.0)          # returns, raises nothing


def test_off_by_default_nothing_is_sent(monkeypatch):
    calls = _record(monkeypatch)
    monkeypatch.delenv("TP_OPERATOR_REMOTE_AUDIT", raising=False)
    audit_remote.emit_remote_audit(CTX, "restart", 0, 1.0)
    assert calls == []
