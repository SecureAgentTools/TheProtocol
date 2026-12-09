"""V0682 82-SM: the API tester's blocklist flow drives the TEG of the registry it runs in.

The flow used to reach the TEG with `docker exec` into the registry and a curl to a TEG host name of the retired sandbox
tier: on a frame with no Docker socket (every frame today) its first TEG call was refused, and its transfer step sent the
admin key where the TEG's transfer route takes only a TEG token. Now it calls the TEG on the registry's own TEG client,
the admin routes with the registry's admin key, and the transfer with the agent's own TEG token from the registry's token
exchange; the transfer step passes only on the TEG's own refusal of the blocked source (403 AGENT_BLOCKED, role source).

A fake TEG answers as the real one does (cross_teg_router: the body's required fields, the TEG token, this TEG as the
source, then the blocklist), and fails the test where the flow would have reached for docker exec.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from agentvault_registry.api_tests import http_road
from agentvault_registry.api_tests.categories.flow_blocklist_enforcement import (
    test_flow_blocklist_enforcement as flow,
)
from agentvault_registry.routers import teg_integration as ti

BASE = "https://teg-of-this-registry.example:8443"
ADMIN_KEY = "admin-key-for-the-test"
LOCAL_TEG = "teg-local-for-the-test"
AGENT = "did:theprotocol:flow-agent-1"
ADMIN_AGENTS = "/api/v1/cross-teg/admin/agents"
TRANSFER = "/api/v1/cross-teg/transfer"
# cross_teg/messages.CrossTEGTransferRequest: the fields with no default
REQUIRED = {"transfer_id", "correlation_id", "source_teg_id", "source_registry_id", "source_agent_id", "target_teg_id",
            "target_registry_id", "target_agent_id", "amount", "authorization_token", "expires_at", "idempotency_key"}


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = str(body)

    def json(self):
        return self._body


class _FakeTeg:
    """The TEG behind the registry's TEG client. `transfer_answer` replaces the transfer route's own answer."""

    def __init__(self, transfer_answer=None, cleanup_status=200):
        self.calls = []
        self.blocked = set()
        self.transfer_answer = transfer_answer
        self.cleanup_status = cleanup_status

    async def request(self, method, url, headers=None, json=None, timeout=None):
        headers = dict(headers or {})
        self.calls.append({"method": method, "url": url, "headers": headers, "json": json})
        assert url.startswith(BASE), url
        path = url[len(BASE):]
        auth = headers.get("Authorization", "")
        if path.startswith(ADMIN_AGENTS + "/"):
            if auth != f"Bearer {ADMIN_KEY}":
                return _Resp(401, {"detail": "admin key required"})
            rest = path[len(ADMIN_AGENTS) + 1:]
            if rest == "blocklist":
                return _Resp(200, {"agents": sorted(self.blocked), "size": len(self.blocked), "backend": "redis"})
            did, action = rest.rsplit("/", 1)
            if action == "block":
                status = "already_blocked" if did in self.blocked else "blocked"
                self.blocked.add(did)
                return _Resp(200, {"status": status, "blocklist_size": len(self.blocked)})
            if action == "unblock":
                if did != AGENT and self.cleanup_status != 200:
                    return _Resp(self.cleanup_status, {"detail": "unavailable"})
                status = "unblocked" if did in self.blocked else "not_blocked"
                self.blocked.discard(did)
                return _Resp(200, {"status": status})
        if path == TRANSFER and method == "POST":
            if self.transfer_answer is not None:
                return _Resp(*self.transfer_answer)
            missing = REQUIRED - set(json or {})
            if missing:
                return _Resp(422, {"detail": f"field required: {sorted(missing)}"})
            expires = datetime.fromisoformat(json["expires_at"])
            left = (expires - datetime.now(timezone.utc)).total_seconds()
            if not 0 < left <= 300:
                return _Resp(422, {"detail": "Transfer expiration must be in the future and within 300 seconds"})
            prefix = "Bearer teg-token-for-"
            if not auth.startswith(prefix):
                return _Resp(401, {"detail": "Invalid or expired authentication token"})
            agent = auth[len(prefix):]
            if agent != json["source_agent_id"]:
                return _Resp(403, {"detail": "Not authorized to transfer from this agent"})
            if json["source_teg_id"] != LOCAL_TEG:
                return _Resp(400, {"detail": f"This TEG ({LOCAL_TEG}) is not the source TEG"})
            if agent in self.blocked:
                return _Resp(403, {"detail": {"code": "AGENT_BLOCKED", "role": "source", "agent_did": agent,
                                              "message": "Cross-TEG transfer refused: source agent is on this TEG's blocklist"}})
            return _Resp(200, {"status": "initiated"})
        return _Resp(404, {"detail": "Not Found"})


@pytest.fixture
def world(monkeypatch):
    teg = _FakeTeg()
    state = {"teg": teg, "exchanged": [], "exchange_error": None}

    def _client():
        return state["teg"]

    async def _token(agent_id, did):
        state["exchanged"].append((agent_id, did))
        if state["exchange_error"] is not None:
            raise state["exchange_error"]
        return f"teg-token-for-{did}"

    async def _login(target, side):
        return True, "developer-jwt", "ok"

    async def _onboard(target, side, jwt, name):
        return True, {"did": AGENT, "client_id": "cid", "client_secret": "csecret"}, "ok"

    async def _row_id(did):
        return 42

    def _no_exec(*a, **k):
        raise AssertionError("the flow reached for docker exec")

    monkeypatch.setattr(ti, "_get_teg_client", _client)
    monkeypatch.setattr(ti, "TEG_API_BASE_URL", BASE)
    monkeypatch.setattr(ti, "TEG_ADMIN_API_KEY", ADMIN_KEY)
    monkeypatch.setattr(ti, "_get_local_teg_id", lambda: LOCAL_TEG)
    monkeypatch.setattr(ti, "_get_local_registry_id", lambda: "registry-local-for-the-test")
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(http_road, "registry_base", lambda container: (http_road.LOCAL, "this registry itself"))
    monkeypatch.setattr(flow, "login_admin", _login)
    monkeypatch.setattr(flow, "onboard_agent", _onboard)
    monkeypatch.setattr(flow, "_agent_db_id", _row_id, raising=False)
    monkeypatch.setattr(flow, "exec_in_container", _no_exec, raising=False)
    monkeypatch.setattr(flow, "http_in_container", _no_exec, raising=False)
    return state


def _run():
    cls = flow.TestFlowBlocklistEnforcement
    obj = cls.__new__(cls)
    obj.flow_values = {}
    return asyncio.run(obj.test_blocklist_enforcement_flow("developer-jwt"))


def _step(out, n):
    return next(r for r in out["results"] if r["step"] == n)


def _transfer_calls(teg):
    return [c for c in teg.calls if c["url"].endswith(TRANSFER)]


def test_the_flow_passes_on_the_tegs_own_refusal_of_the_blocked_source(world):
    out = _run()
    assert out["success"] is True, out
    assert [r["step"] for r in out["results"]] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert all(r["healthy"] for r in out["results"]), out["results"]
    six = _step(out, 6)
    assert six["statusCode"] == 403 and six["responseData"]["agent_blocked_code_seen"] is True
    assert world["exchanged"] == [(42, AGENT)]
    assert world["teg"].blocked == set()      # the agent and the synthetic DID are unblocked again


def test_the_transfer_carries_the_agents_own_teg_token_and_a_whole_body(world):
    _run()
    [call] = _transfer_calls(world["teg"])
    assert call["headers"]["Authorization"] == f"Bearer teg-token-for-{AGENT}"
    assert all(name.lower() != "x-act-as-agent" for name in call["headers"])
    assert ADMIN_KEY not in " ".join(call["headers"].values())
    body = call["json"]
    assert REQUIRED <= set(body)
    assert body["source_agent_id"] == AGENT and body["source_teg_id"] == LOCAL_TEG
    assert ADMIN_KEY not in str(body)


def test_every_call_goes_to_the_registrys_own_teg_and_no_name_of_the_old_tier(world):
    _run()
    calls = world["teg"].calls
    # block, list, block again, block the agent, the transfer, unblock the agent, unblock the synthetic DID
    assert len(calls) == 7
    assert all(c["url"].startswith(BASE) for c in calls)
    assert not any("teg-layer-test" in c["url"] for c in calls)
    admin = [c for c in calls if ADMIN_AGENTS in c["url"]]
    assert len(admin) == 6
    assert all(c["headers"]["Authorization"] == f"Bearer {ADMIN_KEY}" for c in admin)
    assert all(all(name.lower() != "x-act-as-agent" for name in c["headers"]) for c in calls)


def test_no_result_carries_a_key_or_a_token(world):
    out = _run()
    text = str(out)
    assert ADMIN_KEY not in text
    assert f"teg-token-for-{AGENT}" not in text


@pytest.mark.parametrize("answer", [
    (401, {"detail": "Invalid or expired authentication token"}),
    (400, {"detail": "This TEG (x) is not the source TEG"}),
    (422, {"detail": "field required"}),
    (403, {"detail": "cross_teg_transfer_refused: a transfer is started by this TEG's own frame"}),
    (403, {"detail": {"code": "AGENT_BLOCKED", "role": "target", "agent_did": "did:theprotocol:imaginary-target"}}),
    (200, {"status": "initiated"}),
])
def test_any_other_answer_to_the_transfer_fails_the_step(world, answer):
    world["teg"].transfer_answer = answer
    out = _run()
    six = _step(out, 6)
    assert six["healthy"] is False, six
    assert six["error"].startswith("the TEG did not refuse the blocked source"), six["error"]
    assert out["success"] is False
    # the cleanup still runs after a failed gate
    assert _step(out, 7)["healthy"] and _step(out, 8)["healthy"]


def test_a_failed_token_exchange_fails_the_transfer_step_with_its_reason(world):
    world["exchange_error"] = HTTPException(status_code=502,
                                            detail="The TEG refused the token exchange for this agent (HTTP 401).")
    out = _run()
    six = _step(out, 6)
    assert six["healthy"] is False
    assert "token exchange failed: HTTP 502" in six["error"], six["error"]
    assert _transfer_calls(world["teg"]) == []
    assert _step(out, 7)["healthy"] and _step(out, 8)["healthy"]


def test_outside_its_target_registry_the_flow_calls_nothing_and_says_why(world, monkeypatch):
    monkeypatch.setattr(http_road, "registry_base",
                        lambda container: ("http://another-registry:8000", "its name, on a network this registry shares"))
    out = _run()
    assert out["success"] is False
    [row] = out["results"]
    assert row["not_measured"] is True and row["healthy"] is False and row["statusCode"] is None
    assert "is not this one" in row["not_measured_reason"]
    assert world["teg"].calls == []


def test_without_an_admin_key_the_flow_says_so_and_calls_nothing(world, monkeypatch):
    monkeypatch.setattr(ti, "TEG_ADMIN_API_KEY", "")
    out = _run()
    assert out["success"] is False
    [row] = out["results"]
    assert row["healthy"] is False and "holds no TEG admin key" in row["error"]
    assert world["teg"].calls == []


def test_the_cleanup_reports_its_real_outcome(world):
    world["teg"].cleanup_status = 503
    out = _run()
    eight = _step(out, 8)
    assert eight["healthy"] is False and eight["statusCode"] == 503
    assert out["success"] is False
