"""V0683 83-SW: the admin bridge reads the findings inbox and the swarm scanner's settings, and writes a person's decision.

Six admin tools, each one call to its admin route on this registry: the inbox (filtered by state or detector), a decision
on a finding (its key one path segment, whatever it holds), the settings with the exclusions beside them, a new settings
version, an exclusion added, an exclusion removed. A refusal comes back as the route's status and words, never as an
empty answer; a caller who is no admin is refused before any request; each tool is dispatched, described and filed.
"""
from __future__ import annotations

import asyncio
from urllib.parse import unquote

import pytest

from agentvault_registry.mcp import tools_admin as ta
from agentvault_registry.mcp.auth_bridge import MCPAuthContext, MCPAuthError

NAMES = {
    "theprotocol_getForensicFindings": ta.get_forensic_findings,
    "theprotocol_setForensicFindingState": ta.set_forensic_finding_state,
    "theprotocol_getSwarmScannerSettings": ta.get_swarm_scanner_settings,
    "theprotocol_setSwarmScannerSettings": ta.set_swarm_scanner_settings,
    "theprotocol_addSwarmExclusion": ta.add_swarm_exclusion,
    "theprotocol_removeSwarmExclusion": ta.remove_swarm_exclusion,
}
ADMIN = MCPAuthContext(auth_type="developer", developer_id=1, is_admin=True, raw_token="admin-token")
MEMBER = MCPAuthContext(auth_type="developer", developer_id=2, is_admin=False, raw_token="member-token")


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = str(body)

    def json(self):
        return self._body


class _Client:
    sent: list = []
    answer = (200, {"ok": True})

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, method, url, **kw):
        _Client.sent.append({"method": method, "url": url, "json": kw.get("json"), "params": kw.get("params")})
        return _Resp(*_Client.answer)


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setattr(ta.httpx, "AsyncClient", _Client)
    _Client.sent = []
    _Client.answer = (200, {"ok": True})
    return _Client.sent


def _path(url: str) -> str:
    return url.split("://", 1)[-1].split("/", 1)[1] if "://" in url else url


def test_the_inbox_is_read_with_its_filters(sent):
    asyncio.run(ta.get_forensic_findings(ADMIN, status="dismissed", detector="fanin"))
    asyncio.run(ta.get_forensic_findings(ADMIN))
    assert [(s["method"], _path(s["url"]), s["params"]) for s in sent] == [
        ("GET", "api/v1/admin/forensics/findings", {"status": "dismissed", "detector": "fanin"}),
        ("GET", "api/v1/admin/forensics/findings", None)]


def test_a_decision_names_its_finding_as_one_segment_and_carries_its_note(sent):
    key = "swarm:peel:did:theprotocol:sbx.test:a/b?c"
    asyncio.run(ta.set_forensic_finding_state(ADMIN, key, "resolved", "a payroll run"))
    s = sent[0]
    head, tail = _path(s["url"]).rsplit("/", 1)
    seg = head[len("api/v1/admin/forensics/findings/"):]
    assert (s["method"], tail, s["json"]) == ("POST", "state", {"state": "resolved", "note": "a payroll run"})
    assert "/" not in seg and "?" not in seg and unquote(seg) == key
    asyncio.run(ta.set_forensic_finding_state(ADMIN, "reg:bridge_locked", "open"))
    assert sent[1]["json"] == {"state": "open"}


def test_the_settings_come_with_the_exclusions_and_a_new_version_is_saved(sent):
    out = asyncio.run(ta.get_swarm_scanner_settings(ADMIN))
    assert set(out) == {"settings", "exclusions"}
    asyncio.run(ta.set_swarm_scanner_settings(ADMIN, {"fanin": {"min_payers": 25}}, "fewer payers"))
    assert [(s["method"], _path(s["url"]), s["json"]) for s in sent] == [
        ("GET", "api/v1/admin/forensics/swarm/config", None),
        ("GET", "api/v1/admin/forensics/swarm/exclusions", None),
        ("PUT", "api/v1/admin/forensics/swarm/config", {"changes": {"fanin": {"min_payers": 25}}, "note": "fewer payers"})]


def test_an_exclusion_is_added_and_removed(sent):
    asyncio.run(ta.add_swarm_exclusion(ADMIN, "developer", 681, "the simulator"))
    asyncio.run(ta.remove_swarm_exclusion(ADMIN, "4"))
    assert [(s["method"], _path(s["url"]), s["json"]) for s in sent] == [
        ("POST", "api/v1/admin/forensics/swarm/exclusions", {"kind": "developer", "value": "681", "reason": "the simulator"}),
        ("DELETE", "api/v1/admin/forensics/swarm/exclusions/4", None)]


def test_what_cannot_be_sent_is_refused_before_any_request(sent):
    assert "error" in asyncio.run(ta.remove_swarm_exclusion(ADMIN, "4; drop"))
    assert "error" in asyncio.run(ta.add_swarm_exclusion(ADMIN, "agent", "did:theprotocol:x", ""))
    assert "error" in asyncio.run(ta.set_forensic_finding_state(ADMIN, "", "open"))
    assert "error" in asyncio.run(ta.set_swarm_scanner_settings(ADMIN, ["not", "an", "object"]))
    assert sent == []


def test_a_refusal_comes_back_with_its_status_and_words(sent):
    _Client.answer = (404, {"detail": "no finding has that key"})
    out = asyncio.run(ta.set_forensic_finding_state(ADMIN, "swarm:fanin:x", "dismissed"))
    assert out["status_code"] == 404 and "no finding has that key" in out["detail"] and out.get("upstream_error")
    _Client.answer = (409, {"detail": "that account is already left out"})
    out = asyncio.run(ta.add_swarm_exclusion(ADMIN, "agent", "did:theprotocol:x", "twice"))
    assert out["status_code"] == 409


def test_a_caller_who_is_no_admin_is_refused_before_any_request(sent):
    for name, fn in NAMES.items():
        args = {
            "theprotocol_setForensicFindingState": ("k", "open"),
            "theprotocol_setSwarmScannerSettings": ({},),
            "theprotocol_addSwarmExclusion": ("agent", "did:theprotocol:x", "r"),
            "theprotocol_removeSwarmExclusion": (1,),
        }.get(name, ())
        with pytest.raises(MCPAuthError):
            asyncio.run(fn(MEMBER, *args))
    assert sent == []


def test_each_tool_is_dispatched_described_and_filed():
    from agentvault_registry.mcp import server_admin, tool_categories

    described = {s["name"]: s for s in ta.ADMIN_TOOL_SCHEMAS}
    for name, fn in NAMES.items():
        assert server_admin.ADMIN_TOOL_DISPATCH.get(name) is fn, name
        assert name in described and described[name].get("description"), name
        assert tool_categories.get_category(name, is_admin=True) == "enforcement-security", name
