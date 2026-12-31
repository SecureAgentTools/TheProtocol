"""§MCPSWEEP 2026-09-27 — an MCP tool's recovery and one-time credentials never reach the audit log as written.

Every tools/call writes its arguments, sanitized, into security_audit_logs. The sanitizer redacts a key whose name
carries a credential word (jwt, secret, password, token, ...), and none of those words is in `recovery_key`
(authRecoverAccount), `backup_code` (authRecover2FA), `activation_code` (activateOperator), `current_code`
(regenerateBackupCodes) or a licence key, so each of those arguments was recorded as written. Pinned with a control:
names that only look alike (a country code, a status code) stay readable.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from agentvault_registry.mcp.audit_sanitizer import sanitize_args, sanitize_result, sanitize_stored_details  # noqa: E402

SECRET = "phase6-secret-value-that-must-not-survive"


def test_recovery_and_one_time_credentials_are_redacted():
    args = {"email": "a@example.invalid", "recovery_key": SECRET, "backup_code": SECRET, "activation_code": SECRET,
            "current_code": SECRET, "totp_code": SECRET, "federation_license_key": SECRET, "licence_key": SECRET}
    out = sanitize_args(args)
    leaked = sorted(k for k, v in out.items() if v == SECRET)
    assert not leaked, f"written to the audit row as-is: {leaked}"
    assert out["email"] == "a@example.invalid"


def test_control_lookalike_names_stay_readable():
    out = sanitize_args({"country_code": "DE", "status_code": 404, "code_version": "v1"})
    assert out == {"country_code": "DE", "status_code": 404, "code_version": "v1"}


def test_an_argument_named_only_code_is_hidden_and_an_answers_error_code_is_not():
    """V0691 90-SM number 13: `code` alone is a one-time code or an invitation code in a call's arguments, at any depth and
    in a body given as text; in an answer it is an error's machine code and stays readable."""
    args = {"code": "123456", "Code": "654321", "arguments": {"code": "INV-1"}, "body": '{"code": "INV-2", "name": "n"}',
            "reason_code": "spam", "country_code": "DE", "items": [{"code": "INV-3"}]}
    kept = json.dumps(sanitize_args(args))
    for given in ("123456", "654321", "INV-1", "INV-2", "INV-3"):
        assert given not in kept, given
    assert "spam" in kept and "DE" in kept
    answer = {"content": [{"type": "text", "text": '{"code": "NOT_YOUR_LEDGER", "detail": "no"}'}], "code": "rate"}
    shown = json.dumps(sanitize_result(answer))
    assert "NOT_YOUR_LEDGER" in shown and '"rate"' in shown


def test_a_row_stored_before_is_served_with_the_argument_hidden():
    stored = {"args": {"code": "123456"}, "result_summary": {"code": "rate"}, "code": "policy"}
    for given in (stored, json.dumps(stored)):
        served = sanitize_stored_details(given)
        text = served if isinstance(served, str) else json.dumps(served)
        assert "123456" not in text and "rate" in text and "policy" in text
