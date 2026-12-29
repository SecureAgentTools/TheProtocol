"""D6-017 (2026-10-16): unlockUnits releases the position it names, and only that position.

The tool took a stake_id, looked up that position's AMOUNT and posted only the amount to /staking/unstake, which then
released it from the agent's unlocked positions oldest first: a different position than the one named could go, and a
named position still under its lock did not stop that. The route has named a position since §FESUITE (`position_id`:
a locked one is refused with its unlock date, nothing else is touched, tests/test_staking_unstake_position.py); the
tool now sends it. A position my-positions lists as already released is no position to release.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.mcp import tools_agent

POSITIONS = [
    {"id": 11, "agent_did": "did:theprotocol:me", "amount": "5", "status": "active", "canUnstake": True},
    {"id": 12, "agent_did": "did:theprotocol:me", "amount": "7", "status": "unstaked", "canUnstake": False},
    {"id": 13, "agent_did": "did:theprotocol:me", "amount": "9", "status": "active", "canUnstake": False},
]


class _Auth:
    raw_token = "agent-jwt"
    agent_did = "did:theprotocol:me"
    auth_type = "agent"


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.headers, self.text = {"content-type": "application/json"}, "{}"

    def json(self):
        return self._body


class _Client:
    posts: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None, **k):
        assert url.endswith("/api/v1/staking/my-positions")
        return _Resp(200, POSITIONS)

    async def post(self, url, json=None, headers=None, **k):
        _Client.posts.append((url, json))
        return _Resp(200, {"transaction_id": "tx-1", "stake_id": str(json.get("position_id")), "amount": json["amount"]})


@pytest.fixture
def posts(monkeypatch):
    _Client.posts = []
    monkeypatch.setattr(tools_agent.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(tools_agent, "require_agent_auth", lambda auth: None)
    return _Client.posts


def test_the_release_names_the_position_and_its_whole_amount(posts):
    out = asyncio.run(tools_agent.unstake_tokens(_Auth(), stake_id="13"))
    assert posts == [(f"{tools_agent.REGISTRY_SELF_URL}/api/v1/staking/unstake", {"amount": "9", "position_id": "13"})]
    assert out["status"] == "unstaked" and out["stake_id"] == "13" and out["unstaked_amount"] == "9"


def test_the_body_is_one_the_route_reads_whole(posts):
    """position_id is a field of the route's own model, so pydantic keeps it (a dropped field would answer 200)."""
    from agentvault_registry.schemas_enhanced import UnstakeRequest
    asyncio.run(tools_agent.unstake_tokens(_Auth(), stake_id="11"))
    req = UnstakeRequest(**posts[-1][1])
    assert req.position_id == "11" and str(req.amount) == "5"


def test_a_released_position_is_not_released_again_and_nothing_is_posted(posts):
    out = asyncio.run(tools_agent.unstake_tokens(_Auth(), stake_id="12"))
    assert "already unlocked" in out["error"] and posts == []


class _Route(_Client):
    """The release route as it answers: a stored answer for a key it has seen, before anything else; else the route's own rule
    for a named position (_positions_for_unstake) over the positions still active, and the released one reads "unstaked"."""
    rows: list = []
    stored: dict = {}
    released: list = []

    async def get(self, url, headers=None, **k):
        return _Resp(200, [dict(p) for p in _Route.rows])

    async def post(self, url, json=None, headers=None, **k):
        from decimal import Decimal
        from types import SimpleNamespace
        from fastapi import HTTPException
        from agentvault_registry.routers.staking_enhanced import _positions_for_unstake
        _Client.posts.append((url, json))
        key = (headers or {}).get("Idempotency-Key")
        if key in _Route.stored:
            body, first = _Route.stored[key]
            assert body == json, "the route refuses one key used with another body"
            return _Resp(200, first)
        active = [SimpleNamespace(id=str(p["id"]), amount=Decimal(p["amount"]), lock_period_days=0, staked_at=None, row=p)
                  for p in _Route.rows if p["status"] == "active"]
        try:
            (pos,) = _positions_for_unstake(active, json.get("position_id"), Decimal(json["amount"]), None)
        except HTTPException as e:
            return _Resp(e.status_code, {"detail": e.detail})
        pos.row["status"] = "unstaked"
        _Route.released.append(pos.id)
        answer = {"transaction_id": f"tx-{len(_Route.released)}", "stake_id": pos.id, "amount": json["amount"]}
        if key:
            _Route.stored[key] = (dict(json), answer)
        return _Resp(200, answer)


@pytest.fixture
def route(posts, monkeypatch):
    _Route.rows, _Route.stored, _Route.released = [dict(p) for p in POSITIONS], {}, []
    monkeypatch.setattr(tools_agent.httpx, "AsyncClient", _Route)
    return _Route


def _unlock(stake_id, key=None):
    return asyncio.run(tools_agent.unstake_tokens(_Auth(), stake_id=stake_id, idempotency_key=key))


def test_the_same_key_twice_releases_once_and_gives_the_first_answer_again(route):
    first, again = _unlock("11", "press-1"), _unlock("11", "press-1")
    assert first == again and first["status"] == "unstaked" and first["unstaked_amount"] == "5", (first, again)
    assert route.released == ["11"]


def test_a_new_key_on_a_released_position_is_refused_and_nothing_else_is_released(route, posts):
    out = _unlock("12", "press-2")
    assert "No active lock position with that id" in out["error"], out
    assert route.released == [] and [b["position_id"] for _u, b in posts] == ["12"]
    assert [p["status"] for p in route.rows] == ["active", "unstaked", "active"]


def test_without_a_key_a_repeat_is_stopped_before_the_route(route, posts):
    _unlock("11")
    out = _unlock("11")
    assert "already unlocked" in out["error"] and route.released == ["11"] and len(posts) == 1, out


def test_control_an_unknown_id_posts_nothing(posts):
    out = asyncio.run(tools_agent.unstake_tokens(_Auth(), stake_id="99"))
    assert "not found" in out["error"] and posts == []
