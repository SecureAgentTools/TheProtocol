"""V0685 85-PR: getSwarmScannerSettings answers the failure of either of its two reads.

The tool reads the settings and the exclusions with two admin calls. It used to put both answers in one success
({"settings": ..., "exclusions": ...}) even when one of them was a refusal, so the caller got a success that held a 503
(84-PR found it: the tester's contract had to learn to look inside). A read that failed is now the answer, in the shape
every other failing read here has: the route's status and words, or the raised error.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.mcp import tools_admin as ta
from agentvault_registry.mcp.audit import answer_failure
from agentvault_registry.mcp.auth_bridge import MCPAuthContext

ADMIN = MCPAuthContext(auth_type="developer", developer_id=1, is_admin=True, raw_token="admin-token")
CONFIG = "/api/v1/admin/forensics/swarm/config"
EXCLUSIONS = "/api/v1/admin/forensics/swarm/exclusions"


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self):
        return self._body


def _client(answers, sent, raises=None):
    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, method, url, **kw):
            path = "/" + url.split("://", 1)[-1].split("/", 1)[1]
            sent.append(path)
            if raises and path in raises:
                raise raises[path]
            return _Resp(*answers[path])

    return Client


def run(monkeypatch, answers, raises=None):
    sent: list = []
    monkeypatch.setattr(ta.httpx, "AsyncClient", _client(answers, sent, raises))
    return asyncio.run(ta.get_swarm_scanner_settings(ADMIN)), sent


GOOD = {CONFIG: (200, {"config": {"fanin": {"min_payers": 20}}}), EXCLUSIONS: (200, {"exclusions": []})}


def test_two_reads_that_succeed_are_one_success(monkeypatch):
    out, sent = run(monkeypatch, GOOD)
    assert out == {"settings": {"config": {"fanin": {"min_payers": 20}}}, "exclusions": {"exclusions": []}}
    assert sent == [CONFIG, EXCLUSIONS] and answer_failure(out) is None


def test_a_settings_read_that_is_refused_is_the_answer(monkeypatch):
    out, sent = run(monkeypatch, {**GOOD, CONFIG: (503, {"detail": "the scanner is starting"})})
    assert out["status_code"] == 503 and out["path"] == CONFIG and "starting" in out["detail"]
    assert "settings" not in out and "exclusions" not in out
    assert answer_failure(out) == {"text": out["upstream_error"], "status": 503}
    assert sent == [CONFIG]                       # nothing more is asked once the first read has failed


def test_an_exclusions_read_that_is_refused_is_the_answer(monkeypatch):
    out, sent = run(monkeypatch, {**GOOD, EXCLUSIONS: (500, {"detail": "no table"})})
    assert out["status_code"] == 500 and out["path"] == EXCLUSIONS
    assert "settings" not in out and answer_failure(out) is not None
    assert sent == [CONFIG, EXCLUSIONS]


@pytest.mark.parametrize("which", [CONFIG, EXCLUSIONS])
def test_a_read_that_raised_is_the_answer(monkeypatch, which):
    out, _sent = run(monkeypatch, GOOD, raises={which: RuntimeError("connection reset")})
    assert "connection reset" in out["error"] and "settings" not in out
    assert answer_failure(out) is not None


def test_a_read_that_answers_an_empty_settings_object_is_not_a_failure(monkeypatch):
    out, _sent = run(monkeypatch, {CONFIG: (200, {}), EXCLUSIONS: (200, {"exclusions": []})})
    assert out == {"settings": {}, "exclusions": {"exclusions": []}}


def test_a_blank_upstream_error_in_a_good_body_is_not_a_failure(monkeypatch):
    body = {"config": {}, "upstream_error": "  "}                   # the audit reads only a non-blank one as an error
    out, _sent = run(monkeypatch, {**GOOD, CONFIG: (200, body)})
    assert out["settings"] == body and answer_failure(out) is None
