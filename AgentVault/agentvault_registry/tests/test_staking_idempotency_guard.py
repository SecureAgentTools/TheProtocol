"""The staking routes' keys (§MONEY, rewritten by 92-UK2).

Until 92-UK2 the three routes read and wrote `idempotency_keys` themselves: a key was kept only after the route had ended, so
a second press while the first ran locked twice. They now keep their keys in the one layer of every other units route
(`run_once`), and the TEG keeps the number of each lock and release, so what these rows hold the source to is:

- every one of the three runs under `run_once`, with the caller's key;
- a lock and a release are never marked as sent: the TEG answers the same number from its own row, so a repeat after a lost
  answer must run and write what is missing here;
- the retired claim sends without a number, so it is marked before it sends.

The behaviour itself is pressed in test_staking_numbers_92uk2_db.py.
"""
from __future__ import annotations

import ast
import pathlib

_SRC = (
    pathlib.Path(__file__).resolve().parents[1]
    / "src" / "agentvault_registry" / "routers" / "staking_enhanced.py"
)
_ROUTES = ("stake_tokens", "unstake_tokens", "claim_staking_rewards")


def _routes() -> dict:
    tree = ast.parse(_SRC.read_text())
    found = {n.name: n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name in _ROUTES}
    assert sorted(found) == sorted(_ROUTES), f"routes not found: {sorted(set(_ROUTES) - set(found))}"
    return found


def _calls(node: ast.AST, name: str) -> list:
    return [c for c in ast.walk(node) if isinstance(c, ast.Call)
            and (getattr(c.func, "id", None) == name or getattr(c.func, "attr", None) == name)]


def test_every_staking_route_keeps_its_key_in_the_one_layer():
    for name, route in _routes().items():
        [call] = _calls(route, "run_once")
        key = call.args[1]
        assert isinstance(key, ast.Name) and key.id == "idempotency_key", f"{name}: run_once does not get the caller's key"
    source = _SRC.read_text()
    for gone in ("check_idempotency", "save_idempotency"):
        assert gone not in source, f"{gone}: a route reads or writes a key of its own again"


def test_only_the_send_without_a_number_is_marked_as_sent():
    routes = _routes()
    for name in ("stake_tokens", "unstake_tokens"):
        assert not _calls(routes[name], "mark_dispatched"), f"{name}: a marked attempt never writes what is missing"
        assert _calls(routes[name], "move_number"), f"{name}: no number goes to the TEG"
    assert _calls(routes["claim_staking_rewards"], "mark_dispatched")
