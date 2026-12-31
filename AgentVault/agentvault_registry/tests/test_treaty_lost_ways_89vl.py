"""89-VL: the list of ways that move units between two registries (federation_suite/treaty/lost_ways.py), held to the source.

A place that sends units to another registry and is not in the list turns this red, and so does a place the list names that the
source no longer has, and a TEG route that moves units between registries and is no way's leg.
"""
from __future__ import annotations

import ast
import pathlib
import re
from typing import Dict, Iterable, Optional, Set, Tuple

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import lost_ways as L

_HERE = pathlib.Path(__file__).resolve()
REG = _HERE.parents[1] / "src" / "agentvault_registry"
REG_DIRS = ("routers", "services", "crud", "background_tasks", "core")
LOOPBACK = "teg/cross-registry-transfer"      # a registry asking itself: the legs that cross are the ones it then asks for

_PATH = (r"/(teg/cross-registry-transfer|teg/fx/route-hop|cross-teg/(?:transfer|accept|prepare|commit|abort|never|lock-async|credit-async|"
         r"credit-async-bulk|reverse-async|refund-async|treasury-fund)|admin/fx/(?:move/outcome|move|reservation|reservations)|"
         r"federation/disputes/(?:slash-request|slash-confirmation)|federation/guild/stake|federation/routed-settle-callback)(/\{\})?$")
# an address: nothing but a base before the path (a sentence that names a route has spaces and is not one)
URL = re.compile(r"^(?:https?://[^\s]*|\{\}[^\s]*)?(?:/api/v1)?" + _PATH)
# the functions that move units across, or ask a partner to: a new caller is a new place
PRIMS = {"cross_registry_transfer", "_cross_registry_transfer_run", "partner_escrow_payout",
         "_partner_fx_send", "_partner_teg_post", "_fx_teg_move", "_fx_cross_currency_swap", "_fx_route_1to1_2pc",
         "_fx_route_delegate", "_fx_route_origin"}


def _teg_src() -> Optional[pathlib.Path]:
    for cand in (_HERE.parents[2] / "agentvault_teg_layer_mvp" / "src" / "teg_core_service",
                 pathlib.Path("/agentvault_teg_layer_mvp/src/teg_core_service"),
                 pathlib.Path("/w/teg_src/teg_core_service")):
        if (cand / "core" / "ledger_gate.py").is_file():
            return cand
    return None


def _text(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    return None


def scan(files: Iterable[Tuple[pathlib.Path, str]]) -> Dict[Tuple[str, str], Set[str]]:
    """(name, function) -> what it sends: the paths it addresses and the functions of PRIMS it calls. A route's decorator
    names the side that is asked, so it is not read."""
    hits: Dict[Tuple[str, str], Set[str]] = {}

    def walk(node: ast.AST, name: str, owner: str) -> None:
        decorators = {id(d) for d in getattr(node, "decorator_list", [])}
        for child in ast.iter_child_nodes(node):
            if id(child) in decorators:
                continue
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else owner
            said = _text(child)
            if said is not None:
                found = URL.match(said)
                if found:
                    hits.setdefault((name, inner), set()).add(found.group(1))
                continue
            if isinstance(child, ast.Call):
                f = child.func
                called = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
                if called in PRIMS:
                    hits.setdefault((name, inner), set()).add("call:" + called)
            walk(child, name, inner)

    for path, name in files:
        walk(ast.parse(path.read_text(encoding="utf-8")), name, "<module>")
    return hits


def _registry_files():
    for d in REG_DIRS:
        for p in sorted((REG / d).rglob("*.py")):
            yield p, p.relative_to(REG).as_posix()


def _teg_files(teg: pathlib.Path):
    for p in sorted(teg.rglob("*.py")):
        yield p, "teg:" + p.relative_to(teg).as_posix()


def _listed(teg: bool) -> Set[Tuple[str, str]]:
    return {k for k in {**L.SENDERS, **L.NOT_A_WAY} if k[0].startswith("teg:") is teg}


def test_every_place_of_the_registry_that_sends_units_across_is_in_the_list():
    found = set(scan(_registry_files()))
    listed = _listed(teg=False)
    assert not found - listed, f"a place that sends units to another registry and no way names it: {sorted(found - listed)}"
    assert not listed - found, f"the list names a place the source no longer has: {sorted(listed - found)}"


def test_every_place_of_the_teg_that_sends_units_across_is_in_the_list():
    teg = _teg_src()
    if teg is None:
        pytest.skip("the TEG's source is not mounted here (CI: /w/teg_src; image runs: /agentvault_teg_layer_mvp): NOT MEASURED")
    found = set(scan(_teg_files(teg)))
    listed = _listed(teg=True)
    assert not found - listed, f"a TEG place that sends units to another registry and no way names it: {sorted(found - listed)}"
    assert not listed - found, f"the list names a TEG place the source no longer has: {sorted(listed - found)}"


def _gate_routes(teg: pathlib.Path) -> Set[str]:
    """The cross-TEG routes the TEG's own ledger gate counts as moving units, without their ids."""
    out: Set[str] = set()
    for node in ast.walk(ast.parse((teg / "core" / "ledger_gate.py").read_text(encoding="utf-8"))):
        target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0] if isinstance(node, ast.Assign) else None
        if isinstance(target, ast.Name) and target.id in ("STARTING", "FINISHING"):
            for _method, route in ast.literal_eval(node.value):
                if route.startswith("/api/v1/cross-teg/"):
                    out.add(route[len("/api/v1/"):].split("/{")[0])
    return out


def test_every_cross_teg_route_the_gate_counts_is_a_leg_of_a_way():
    teg = _teg_src()
    if teg is None:
        pytest.skip("the TEG's source is not mounted here (CI: /w/teg_src; image runs: /agentvault_teg_layer_mvp): NOT MEASURED")
    routes = _gate_routes(teg)
    assert len(routes) >= 10, routes        # the reader found the gate's two lists
    legs = {leg for w in L.WAYS for leg in w.legs}
    assert not routes - legs, f"the TEG moves units on a route no way tries a lost answer on: {sorted(routes - legs)}"


def test_every_route_a_partner_may_write_to_on_the_exchange_is_a_leg_of_a_way():
    teg = _teg_src()
    if teg is None:
        pytest.skip("the TEG's source is not mounted here (CI: /w/teg_src; image runs: /agentvault_teg_layer_mvp): NOT MEASURED")
    routes: Set[str] = set()
    for node in ast.walk(ast.parse((teg / "core" / "fx_peers.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "FX_ROUTES":
            routes = {route[len("/api/v1/"):] for method, route in ast.literal_eval(node.value.args[0]) if method == "POST"}
    assert len(routes) >= 3, routes
    legs = {leg for w in L.WAYS for leg in w.legs}
    # a route that only asks is left out, and only while the TEG's ledger gate counts it as one that moves no value
    for node in ast.walk(ast.parse((teg / "core" / "ledger_gate.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "NO_VALUE":
            moves_nothing = {route[len("/api/v1/"):] for _m, route in ast.literal_eval(node.value)}
    assert set(L.ASKS) <= moves_nothing and set(L.ASKS) <= routes, L.ASKS
    assert not routes - legs - set(L.ASKS), f"a partner writes to a route no way tries a lost answer on: {sorted(routes - legs)}"


def test_every_path_a_sender_addresses_is_a_leg_of_a_way():
    found = scan(_registry_files())
    teg = _teg_src()
    if teg is not None:
        found.update(scan(_teg_files(teg)))
    legs = {leg for w in L.WAYS for leg in w.legs}
    paths = {p for k, what in found.items() if k in L.SENDERS for p in what if not p.startswith("call:") and p != LOOPBACK}
    assert not paths - legs, f"a sender asks a path no way names as a leg: {sorted(paths - legs)}"


def test_the_list_holds_together():
    keys = [w.key for w in L.WAYS]
    assert len(keys) == len(set(keys))
    assert set(L.SENDERS.values()) == set(keys), "every way has a place that sends it, and every place a way that exists"
    assert not set(L.SENDERS) & set(L.NOT_A_WAY)
    assert all(w.legs and w.words for w in L.WAYS)


def test_CONTROL_the_scan_finds_a_planted_sender_and_passes_over_prose_and_routes(tmp_path):
    planted = tmp_path / "planted.py"
    planted.write_text(
        'MOVE = "/api/v1/admin/fx/move"\n'
        '@router.post("/api/v1/cross-teg/credit-async")\n'
        'async def asked_of_us():\n'
        '    """POST /api/v1/cross-teg/transfer is what a peer asks."""\n'
        '    return "use POST /api/v1/teg/cross-registry-transfer"\n'
        'async def sends(peer, tid):\n'
        '    await client.post(f"{peer}/api/v1/cross-teg/prepare/{tid}")\n'
        '    await ti.partner_escrow_payout(db)\n', encoding="utf-8")
    assert scan([(planted, "planted.py")]) == {
        ("planted.py", "<module>"): {"admin/fx/move"},
        ("planted.py", "sends"): {"cross-teg/prepare", "call:partner_escrow_payout"}}
