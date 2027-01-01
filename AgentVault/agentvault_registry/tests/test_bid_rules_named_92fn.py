"""92-FN: a check of a bid cannot be added without the list of open tasks saying what it says about it.

services/guild_bid_rules.AT_THE_BID names every call that asks a bidder something. Here the route's own source is read: a new gate in
routers/guild._checks_of_a_bid that the list does not know turns this red."""
import ast
import inspect

from agentvault_registry.routers import guild as G
from agentvault_registry.services import guild_bid_rules as _br

#: Calls in the checks that read a fact and refuse nothing.
READS = {"_agent_reputation"}
#: Said by place_bid itself, around the checks: the order's state and the bidder's own row.
AROUND = {"_br.not_open", "_br.bid_already_there"}


def _name(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_name(node.value)}.{node.attr}"
    return "?"


def _function(fn) -> ast.AsyncFunctionDef:
    return ast.parse(inspect.getsource(fn)).body[0]


def _asked(tree) -> set:
    """Every awaited call and every rule of services/guild_bid_rules asked in `tree`."""
    found = {_name(n.value.func) for n in ast.walk(tree) if isinstance(n, ast.Await) and isinstance(n.value, ast.Call)}
    return found | {_name(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call) and _name(n.func).startswith("_br.")}


def test_every_check_of_a_bid_is_named_for_the_list():
    tree = _function(G._checks_of_a_bid)
    assert _asked(tree) - READS == set(_br.AT_THE_BID) - AROUND
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Raise)], "a check refuses through services/guild_bid_rules or a gate"


def test_the_bid_asks_the_checks_and_the_two_rules_around_them():
    asked = _asked(_function(G.place_bid))
    assert "_checks_of_a_bid" in asked and AROUND <= asked
    assert AROUND <= set(_br.AT_THE_BID)


def test_every_named_rule_is_one_of_the_lists_rules():
    assert {r for r in _br.AT_THE_BID.values() if r} <= set(_br.RULES)
    assert set(_br.OF_ANOTHER_REGISTRY) <= set(_br.RULES)
