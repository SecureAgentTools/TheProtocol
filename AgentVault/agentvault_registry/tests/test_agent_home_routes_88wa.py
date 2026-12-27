"""V0688 88-WA: the route table. Every route behind the registries' gate asks `services/agent_home`, or stands on its short list with a reason.

The test imports the real app, expands the lazy routers the way main.py's own openapi code does, and walks each route's dependency tree for the
callables that make a route a route BETWEEN REGISTRIES (`GATES`). A route found that way must either carry `@asks_agent_home(...)` or be listed in
`services/agent_home_routes.EXEMPT` with its reason. It fails for
  * a gated route that is neither (a new route between registries that names an agent, an owner or a registry and asks nobody),
  * a list entry whose route is gone, or that is not behind the gate any more (a stale reason),
  * a route that is both marked and listed (one answer per route),
  * a door of HAND_DOORS (a login of its own, no gate of ours) that is not there or not marked,
  * a reason that is empty or too short to say anything, and a marker with no field.
It also reads the handler's code against what its marker claims, by the names the code calls (the AST, through the module's names and the names a
function imports inside itself, three calls deep):
  * `via="require"`: the handler itself calls a function of services/agent_home that asks;
  * `via="helper"` and `via="origin"`: `through` names the functions it asks through, the handler reaches each of them, and each of them reaches a call into
    services/agent_home that asks;
  * `via="rule"`: the door has a rule of its own, `through` names its functions, the handler reaches each, and `why` says in a sentence what the rule is.
Controls below show each of these checks fails for a handler that does not do what it says.
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import importlib.util
import inspect
import logging
import os
import sys
import textwrap
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://t:t@localhost:5432/t")
os.environ.setdefault("API_KEY_SECRET", "test-only-secret-value-0123456789abcdef")

from agentvault_registry.services.agent_home_routes import ATTRIBUTE, EXEMPT, HAND_DOORS, PARTNER_BRANCHES  # noqa: E402

# the callables whose presence in a route's dependency tree makes it a route between registries
GATES = frozenset({
    "get_federation_identity", "require_peer_registry_identity", "require_vouched_peer_cert", "_caller_spiffe",
    "get_optional_client_spiffe_id", "require_sync_trigger_identity", "verify_peer_token", "get_didwba_identity", "mtls_peer_identity",
})
SKIP_METHODS = {"HEAD", "OPTIONS"}


def _names(dep):
    for d in getattr(dep, "dependencies", []) or []:
        c = d.call
        yield getattr(c, "__name__", "")
        yield from _names(d)


def _routes():
    """{(METHOD, path): (endpoint, gated)} for every route of the app, lazy routers expanded."""
    from fastapi import routing as fr
    from fastapi.openapi.utils import _get_api_route_for_openapi as api_route
    from agentvault_registry.main import app
    out = {}
    for rc in fr.iter_route_contexts(app.routes):
        r = api_route(rc)
        if r is None:
            continue
        gated = bool(GATES & set(_names(r.dependant)))
        path = getattr(r, "path_format", None) or r.path
        for m in sorted(set(r.methods or ()) - SKIP_METHODS):
            out[(m, path)] = (r.endpoint, gated)
    return out


@pytest.fixture(scope="module")
def table():
    return _routes()


def test_every_gated_route_asks_or_is_listed(table):
    unaccounted = sorted(k for k, (ep, gated) in table.items()
                         if gated and not getattr(ep, ATTRIBUTE, None) and k not in EXEMPT and k not in HAND_DOORS)
    assert not unaccounted, ("routes between registries that neither ask services/agent_home (@asks_agent_home) nor stand on EXEMPT with a reason:\n  "
                             + "\n  ".join(f"{m} {p}" for m, p in unaccounted))


def test_the_list_holds_only_real_gated_routes(table):
    stale = sorted(k for k in EXEMPT if k not in table)
    assert not stale, "EXEMPT names routes that no longer exist:\n  " + "\n  ".join(f"{m} {p}" for m, p in stale)
    not_gated = sorted(k for k in EXEMPT if k in table and not table[k][1])
    assert not not_gated, "EXEMPT names routes that are not behind the registries' gate any more:\n  " + "\n  ".join(f"{m} {p}" for m, p in not_gated)


def test_a_route_is_marked_or_listed_never_both(table):
    both = sorted(k for k in EXEMPT if k in table and getattr(table[k][0], ATTRIBUTE, None))
    assert not both, "routes that are both marked and on EXEMPT:\n  " + "\n  ".join(f"{m} {p}" for m, p in both)


def test_every_reason_says_something():
    thin = sorted(k for k, why in {**EXEMPT, **HAND_DOORS}.items() if len(str(why or "").strip()) < 25)
    assert not thin, f"reasons too short to be a reason: {thin}"


def test_the_hand_doors_exist_and_ask(table):
    for key in HAND_DOORS:
        assert key in table, f"{key} is named in HAND_DOORS and is not a route"
        assert getattr(table[key][0], ATTRIBUTE, None), f"{key} has a login of its own and must carry @asks_agent_home"


VIAS = ("require", "helper", "origin", "rule")
PKG = "agentvault_registry"
DEPTH = 3
# what a route may call in services/agent_home to ask whose agent a DID is, or who the caller is: by the function's name
ASKS = ("require", "speaks_for", "decide", "refusal_for", "refuse_", "bind_caller", "first_card_origin", "settle_update_origin", "presenter_is")


def _key(fn):
    fn = inspect.unwrap(fn)
    return getattr(fn, "__module__", ""), getattr(fn, "__qualname__", "")


def _resolve(spec):
    """'routers.agent_mtls:_deny_if_local_agent' -> the function (module under agentvault_registry, then the attribute path)."""
    module, _, attr = spec.partition(":")
    obj = importlib.import_module(f"{PKG}.{module}")
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


def _called(fn):
    """The functions of this package that `fn` calls by a name it can see: its module's names and what it imports inside itself."""
    fn = inspect.unwrap(fn)
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    except (OSError, TypeError):
        return []
    mod = sys.modules[fn.__module__]
    seen = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            base = importlib.util.resolve_name("." * n.level + (n.module or ""), mod.__package__) if n.level else n.module
            for a in n.names:
                try:
                    seen[a.asname or a.name] = getattr(importlib.import_module(base), a.name, None) or importlib.import_module(f"{base}.{a.name}")
                except ImportError:
                    pass
        elif isinstance(n, ast.Import):
            for a in n.names:
                try:
                    seen[(a.asname or a.name).split(".")[0]] = importlib.import_module(a.name if a.asname else a.name.split(".")[0])
                except ImportError:
                    pass
    out = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name):
            obj = seen.get(f.id, getattr(mod, f.id, None))
        elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
            base = seen.get(f.value.id, getattr(mod, f.value.id, None))
            obj = getattr(base, f.attr, None) if base is not None else None
        else:
            obj = None
        if obj is not None and inspect.isfunction(inspect.unwrap(obj)) and getattr(inspect.unwrap(obj), "__module__", "").startswith(PKG):
            out.append(obj)
    return out


def _reach(fn, depth=DEPTH):
    """{key: function} for `fn` and every function it reaches by calls, `depth` calls deep."""
    found, frontier = {_key(fn): fn}, [fn]
    for _ in range(depth):
        following = []
        for f in frontier:
            for g in _called(f):
                if _key(g) not in found:
                    found[_key(g)] = g
                    following.append(g)
        frontier = following
    return found


def _asks(fn):
    """Does `fn` itself call a function of services/agent_home that asks?"""
    return any(_key(g)[0] == f"{PKG}.services.agent_home" and g.__name__.startswith(ASKS) for g in _called(fn))


def _asks_within(fn):
    return any(_asks(f) for f in _reach(fn).values())


def _mark_problems(mark):
    """What is wrong with a marker as a statement (before it is read against the code): [] when nothing."""
    problems = []
    if not mark["fields"]:
        problems.append("a marker names the request fields it asks about")
    if mark["via"] not in VIAS:
        problems.append(f"unknown via {mark['via']!r}")
    if bool(mark["through"]) != (mark["via"] != "require"):
        problems.append("`through` names the functions a helper, origin or rule door asks through, and no other door has one")
    if (len(mark["why"].strip()) >= 25) != (mark["via"] == "rule"):
        problems.append("a door with a rule of its own says what the rule is, in a sentence (`why`), and no other door has one")
    return problems


def test_a_marker_names_its_fields_and_its_kind(table):
    for key, (ep, _gated) in sorted(table.items()):
        mark = getattr(ep, ATTRIBUTE, None)
        if mark:
            assert not _mark_problems(mark), f"{key}: {_mark_problems(mark)}"


def test_a_door_that_asks_the_function_calls_it_itself(table):
    for key, (ep, _gated) in sorted(table.items()):
        mark = getattr(ep, ATTRIBUTE, None)
        if mark and mark["via"] == "require":
            assert _asks(ep), f"{key}: carries via='require' and the handler calls no function of services/agent_home that asks"


def test_a_door_that_asks_through_a_helper_reaches_it_and_the_helper_asks(table):
    for key, (ep, _gated) in sorted(table.items()):
        mark = getattr(ep, ATTRIBUTE, None)
        if not mark or mark["via"] not in ("helper", "origin"):
            continue
        reached = _reach(ep)
        for spec in mark["through"]:
            target = _resolve(spec)
            assert _key(target) in reached, f"{key}: the handler never calls {spec}, within {DEPTH} calls"
            assert _asks_within(target), f"{key}: {spec} reaches no call into services/agent_home that asks, within {DEPTH} calls"


def test_a_door_with_a_rule_of_its_own_reaches_the_functions_of_the_rule(table):
    rules = 0
    for key, (ep, _gated) in sorted(table.items()):
        mark = getattr(ep, ATTRIBUTE, None)
        if not mark or mark["via"] != "rule":
            continue
        rules += 1
        reached = _reach(ep)
        for spec in mark["through"]:
            assert _key(_resolve(spec)) in reached, f"{key}: the handler never calls {spec}, within {DEPTH} calls"
    assert rules >= 3, "the doors with a rule of their own (the two probe doors, the stake door) are marked as such"


# ── the controls: each check fails for a handler that does not do what its marker says ──

def _liar():
    return 1


def test_the_checks_can_fail():
    from agentvault_registry.routers import agent_mtls, exchange_federation
    helper = _resolve("routers.agent_mtls:_deny_if_local_agent")
    assert _asks(exchange_federation.federated_order) and _asks_within(helper)           # the positives the checks start from
    assert _key(helper) not in _reach(_liar)                                           # a handler that never calls its helper
    assert not _asks(_liar) and not _asks_within(_liar)                                # a handler that asks nobody
    assert not _asks(agent_mtls.probe_rate_gate)                                       # a rule of its own is not the function's question
    assert _key(_resolve("routers.agent_mtls:probe_source_allowed")) in _reach(_resolve("routers.agent_mtls:_fire_probe_core"))      # a chain two calls deep is found


def test_the_depth_is_a_limit_and_a_chain_inside_it_is_found():
    from agentvault_registry.routers import agent_mtls
    handler = agent_mtls.ironhand_probe_remote                                         # handler -> _fire_probe_core -> probe_source_allowed
    source_rule = _key(_resolve("routers.agent_mtls:probe_source_allowed"))
    assert source_rule not in _reach(handler, 1) and source_rule in _reach(handler, 2)


def test_the_marker_check_can_fail():
    good = {"fields": ("x",), "via": "helper", "through": ("routers.guild:_caller_is",), "why": ""}
    assert _mark_problems(good) == [] and _mark_problems({**good, "via": "rule", "why": "a sentence that says what the rule of this door is"}) == []
    for bad in ({**good, "through": ()}, {**good, "via": "require"}, {**good, "via": "rule"}, {**good, "via": "guess"}, {**good, "fields": ()},
                {**good, "why": "a sentence that says what the rule of this door is"}):
        assert _mark_problems(bad), bad


def test_the_marked_routes_are_all_gated_or_hand_doors(table):
    """A marker on a route that is not between registries would hide a missing gate: the marker belongs to gated routes and the hand doors."""
    odd = sorted(k for k, (ep, gated) in table.items() if getattr(ep, ATTRIBUTE, None) and not gated and k not in HAND_DOORS)
    assert not odd, "marked routes that are not behind the gate:\n  " + "\n  ".join(f"{m} {p}" for m, p in odd)


# ── a door that also answers a registry of a partner network ──

PARTNER_ASKS = ("services.guild_cross_root:caller", "services.contract_cross_root:partner_caller")


def _asks_for_a_partner(fn):
    reached = _reach(fn)
    return any(_key(_resolve(spec)) in reached for spec in PARTNER_ASKS)


def test_a_marked_door_that_answers_a_partner_states_that_branch(table):
    """A marker's claim is about the branch that calls services/agent_home; a partner's registry takes another one, and the table says what rules it."""
    missing = sorted(key for key, (ep, _gated) in table.items()
                     if (mark := getattr(ep, ATTRIBUTE, None)) and mark["via"] != "rule" and _asks_for_a_partner(ep) and key not in PARTNER_BRANCHES)
    assert not missing, ("these marked doors ask for a partner caller and PARTNER_BRANCHES does not say what rules that branch:\n  "
                         + "\n  ".join(f"{m} {p}" for m, p in missing))


def test_a_partner_branch_in_the_list_is_a_marked_door_that_reaches_its_rule(table):
    for key, (through, why) in sorted(PARTNER_BRANCHES.items()):
        assert key in table and getattr(table[key][0], ATTRIBUTE, None), f"{key}: listed, and no marked route"
        endpoint = table[key][0]
        assert _asks_for_a_partner(endpoint), f"{key}: listed, and the handler asks for no partner caller"
        reached = _reach(endpoint)
        assert through and len(why.strip()) >= 25, f"{key}: an entry names the functions of the rule and says the rule in a sentence"
        for spec in through:
            assert _key(_resolve(spec)) in reached, f"{key}: the handler never calls {spec}, within {DEPTH} calls"


def test_the_partner_checks_can_fail():
    from agentvault_registry.routers import exchange_federation
    assert _asks_for_a_partner(_resolve("routers.contract_federation:contract_command"))    # a known positive
    assert not _asks_for_a_partner(exchange_federation.federated_order) and not _asks_for_a_partner(_liar)


# ── an order that is not here has no agent to speak for ──

class _Db:
    """The one query the funded-notice route makes: the agent an order belongs to (None: there is no such order here)."""

    def __init__(self, owner):
        self.owner = owner

    async def execute(self, statement):
        return NS(scalar_one_or_none=lambda: self.owner)


def _funded(db):
    from agentvault_registry.routers import exchange_federation as ef
    body = ef.FundedNotice(order_id="o-not-here", sent_amount="1", send_tx_id="t-1", note="a line a stranger wants in the audit trail")
    return asyncio.run(ef.federated_order_funded(body, "spiffe://alpha.test/service/registry", db))


def test_a_funded_notice_for_an_order_that_is_not_here_is_refused_in_enforce(monkeypatch):
    from agentvault_registry.services import agent_home as ah
    monkeypatch.setenv(ah.MODE_ENV, "enforce")
    with pytest.raises(HTTPException) as refused:
        _funded(_Db(None))
    assert refused.value.status_code == 403 and refused.value.detail == ah.SENTENCES[ah.UNKNOWN_SUBJECT]


def test_in_shadow_the_same_notice_goes_through_and_is_counted_and_logged(monkeypatch, caplog):
    from agentvault_registry.services import agent_home as ah
    monkeypatch.setenv(ah.MODE_ENV, "shadow")
    with caplog.at_level(logging.WARNING, logger=ah.logger.name):
        out = _funded(_Db(None))
    assert out["ok"] is True and out["order_id"] == "o-not-here"
    assert any("would refuse unknown_subject" in r.getMessage() and "agora-order-funded" in r.getMessage() and "o-not-here" in r.getMessage()
               for r in caplog.records)


def test_a_route_that_does_not_carry_a_did_still_asks_nothing(monkeypatch):
    """The control for the two above: `require` with no DID is still no question (a route whose DID is optional); only a record that is
    missing is refused, and only by the route that looked it up."""
    from agentvault_registry.services import agent_home as ah
    monkeypatch.setenv(ah.MODE_ENV, "enforce")
    assert asyncio.run(ah.require(object(), "spiffe://alpha.test/service/registry", None, route="t")).why == "no_did"


# ── the doors that hand out a certificate or take a credential ask for a placing, not for the family's word ──

CERTIFICATE_DOORS = (
    ("agentvault_registry.routers.agent_mtls", "_deny_if_local_agent"),               # the register, mint, delete and sign proxies make a certificate path
    ("agentvault_registry.routers.agent_delegation_api", "receive_delegation_credential"),
)


# the doors that move money or cast a weight: the Guild's bid and delivery, the market order and vote, the balance notice. (The stake door asks no agent's home: its rule is
# that the caller is the registry the body names as the order's host, and the stake row held here is the record.)
MONEY_DOORS = (
    ("agentvault_registry.routers.guild", "place_bid_federated"),
    ("agentvault_registry.routers.guild", "submit_federated"),
    ("agentvault_registry.routers.exchange_federation", "federated_order"),
    ("agentvault_registry.routers.exchange_federation", "federated_vote"),             # an act that weighs on a listing: placed like the order
    ("agentvault_registry.routers.teg_integration", "cross_teg_balance_sync"),
    ("agentvault_registry.routers.exchange_federation", "federated_order_funded"),    # V0689 89-AH: it can cancel an order
    ("agentvault_registry.routers.exchange_federation", "federated_certificate"),
    ("agentvault_registry.routers.oauth_federation", "exchange_token"),                    # the token may move units
)


def _require_calls(source):
    tree = ast.parse(textwrap.dedent(source))
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("require", "require_all")]


def _asks_for_a_placing(call):
    return any(k.arg == "placed" and isinstance(k.value, ast.Constant) and k.value.value is True for k in call.keywords)


@pytest.mark.parametrize("module,name", CERTIFICATE_DOORS)
def test_a_certificate_door_asks_for_a_placing(module, name):
    calls = _require_calls(inspect.getsource(getattr(importlib.import_module(module), name)))
    assert calls, f"{module}.{name} no longer asks the function for the agent"
    assert all(_asks_for_a_placing(c) for c in calls), f"{module}.{name} asks without placed=True: the family's word would open it"


@pytest.mark.parametrize("module,name", MONEY_DOORS)
def test_a_money_door_asks_for_a_placing(module, name):
    calls = _require_calls(inspect.getsource(getattr(importlib.import_module(module), name)))
    assert calls, f"{module}.{name} no longer asks the function for the agent"
    assert all(_asks_for_a_placing(c) for c in calls), f"{module}.{name} asks without placed=True: the family's word would open it"


def test_the_placing_check_can_fail():
    bad = "async def f(db):\n    await _home.require(db, who, did, route='x')\n"
    good = "async def f(db):\n    await _home.require(db, who, did, route='x', placed=True)\n"
    assert [_asks_for_a_placing(c) for c in _require_calls(bad)] == [False]
    assert [_asks_for_a_placing(c) for c in _require_calls(good)] == [True]
    several = "async def f(db):\n    await _home.require_all(db, who, [a, b], route='x')\n"
    assert [_asks_for_a_placing(c) for c in _require_calls(several)] == [False]       # a route that asks for several agents is read too
    assert _require_calls("async def f(db):\n    return 1\n") == []

