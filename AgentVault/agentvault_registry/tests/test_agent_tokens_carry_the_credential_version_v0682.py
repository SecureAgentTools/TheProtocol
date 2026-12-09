"""V0682 82-S2 (D34): every agent token the registry mints from an agent's row carries the agent's credential version.

A token minted from an agent's credential carries `cv` (D6-281), and every path that admits an agent token refuses one
whose `cv` no longer matches the agent's stored credential, so resetting or rotating the credential ends each such token
at once. Four mints built the claims by hand and carried no `cv`, so a reset left their tokens alive to their expiry: the
A2A purse settlement's bearer (10 minutes), the canary hub's (the default lifetime) and the exchange gateway's two
repatriation passes (10 minutes). They mint through agent_token_claims now.

The gate reads the registry's source: agent claims (a dict, or dict(...), with "sub" and "type": "agent", or "agent"
assigned to a ["type"] key) are built only in security.py's agent_token_claims and create_owner_session_token. The owner
session token carries no `cv` by design: it is minted from the owner's session and ends with it (owner_token_refusal).
Then each internal mint is asked through the real verifier and the real refusal: its token carries the agent's `cv`, a
reset of the credential ends it, and its `act` claim and its lifetime are what they were.

RED on #37 (43a67ee2b): the gate names the four hand-built mints; the purse's token carries no `cv` and outlives the
reset; the canary hub's and the gateway's helpers do not exist yet. Controls: a token whose credential is unchanged is
admitted; the gate's reader finds every shape of hand-built claim set it is shown, and passes a dict that is no token.
"""
from __future__ import annotations

import ast
import pathlib
import time
from types import SimpleNamespace

import jwt as pyjwt
import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
# api_tests/ are drivers run against live registries, not the registry's own mints; static/ holds the console.
SKIP = ("api_tests/", "static/")
ALLOWED = {("security.py", "agent_token_claims"), ("security.py", "create_owner_session_token")}
HAND = "did:theprotocol:test:hand-d34"
ACT = {
    "purse": {"sub": "service:a2a-settle", "reason": "anchored-hand", "hand": HAND},
    "canary": {"sub": "service:canary-hub", "reason": "canary"},
    "gateway": {"sub": "service:exchange-gateway", "reason": "repatriation"},
}
MINUTES = {"purse": 10, "canary": None, "gateway": 10}   # None: the registry's default access-token lifetime


def _is_agent(node) -> bool:
    return isinstance(node, ast.Constant) and node.value == "agent"


def agent_claim_sites(tree: ast.AST, rel: str) -> list:
    """(file, enclosing function) of every agent claim set built in one module."""
    found = []

    def visit(node, func):
        for child in ast.iter_child_nodes(node):
            here = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else func
            if isinstance(child, ast.Dict):
                keys = {k.value: v for k, v in zip(child.keys, child.values)
                        if isinstance(k, ast.Constant) and isinstance(k.value, str)}
                if "sub" in keys and _is_agent(keys.get("type")):
                    found.append((rel, here))
            elif isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id == "dict":
                kw = {k.arg: k.value for k in child.keywords if k.arg}
                if "sub" in kw and _is_agent(kw.get("type")):
                    found.append((rel, here))
            elif isinstance(child, ast.Assign) and _is_agent(child.value):
                for t in child.targets:
                    if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == "type":
                        found.append((rel, here))
            visit(child, here)

    visit(tree, None)
    return found


def _registry_sites() -> set:
    sites = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if rel.startswith(SKIP):
            continue
        sites += agent_claim_sites(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)), rel)
    return set(sites)


def test_agent_claims_are_made_in_one_place():
    sites = _registry_sites()
    assert sites == ALLOWED, f"agent claims built outside agent_token_claims: {sorted(sites - ALLOWED)}"


def test_control_the_reader_finds_each_shape_of_hand_built_claims():
    tree = ast.parse(
        "def literal(a):\n"
        "    return create_access_token({'sub': a.did, 'type': 'agent', 'agent_id': str(a.id)})\n"
        "def assigned(a):\n"
        "    claims = {'sub': a.did}\n"
        "    claims['type'] = 'agent'\n"
        "    return claims\n"
        "async def called(a):\n"
        "    return dict(sub=a.did, type='agent')\n"
        "def no_token(a):\n"
        "    return {'type': 'agent', 'did': a.did}\n"
    )
    assert sorted(agent_claim_sites(tree, "x.py")) == [("x.py", "assigned"), ("x.py", "called"), ("x.py", "literal")]


def _agent(secret: str = "stored-hash-1"):
    return SimpleNamespace(did="did:theprotocol:test:agent-d34", id=7, hashed_client_secret=secret, status="active")


def _mint(name: str, agent) -> str:
    if name == "purse":
        from agentvault_registry.routers import a2a_payment
        return a2a_payment._purse_settle_bearer(agent, HAND)
    if name == "canary":
        from agentvault_registry.routers import agent_mtls
        return agent_mtls._canary_hub_bearer(agent)
    from agentvault_registry.services import exchange_service
    return exchange_service._gateway_bearer(agent, "repatriation")


@pytest.mark.parametrize("name", sorted(ACT))
async def test_an_internal_mint_carries_the_credential_version_and_a_reset_ends_it(name):
    from agentvault_registry import security
    agent = _agent()
    info = await security.verify_agent_token(None, _mint(name, agent))
    assert (info["did"], info["id"], info["act"]) == (agent.did, agent.id, ACT[name]), info
    assert info["cv"] is not None and info["cv"] == security.agent_credential_version(agent), info
    assert await security.agent_token_refusal(None, info, agent) is None          # control: the credential unchanged
    why = await security.agent_token_refusal(None, info, _agent(secret="stored-hash-2"))
    assert why and "reset" in why, f"the {name} token outlived a reset of the credential: {why!r}"


@pytest.mark.parametrize("name", sorted(MINUTES))
def test_an_internal_mint_keeps_its_lifetime(name):
    from agentvault_registry import security
    claims = pyjwt.decode(_mint(name, _agent()), security.SECRET_KEY, algorithms=[security.ALGORITHM])
    want = (MINUTES[name] or security.ACCESS_TOKEN_EXPIRE_MINUTES) * 60
    assert abs((claims["exp"] - time.time()) - want) < 60, (name, claims["exp"] - time.time(), want)
