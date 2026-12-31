"""91-SI: every address the registry asks another network's ledger is one that ledger lets a peer ask.

The job that ends a cut exchange, and the administrators' closing of a held letter, read what another ledger holds. They asked on a route
a peer is refused on (403), so neither could end anything between two networks. This test reads the registry's source for the ledger's
exchange paths and the ledger's source for what a peer and a partner root's network may ask, and holds one against the other.
"""
from __future__ import annotations

import ast
import pathlib
import re
from typing import Optional

import pytest

_HERE = pathlib.Path(__file__).resolve()
REG = _HERE.parents[1] / "src" / "agentvault_registry"

# what the registry sends to a ledger that may be another network's; a new path is added here, with its method, or to OWN_ONLY
ASKED_OF_ANOTHER = {
    ("GET", "/api/v1/admin/fx/reserve"),
    ("POST", "/api/v1/admin/fx/move"),
    ("POST", "/api/v1/admin/fx/move/outcome"),
    ("POST", "/api/v1/admin/fx/reservation"),
    ("POST", "/api/v1/admin/fx/reservations"),
}
OWN_ONLY = {"/api/v1/admin/fx/peers"}      # this network's own ledger is asked who its peers are


def _teg_core() -> Optional[pathlib.Path]:
    for cand in (_HERE.parents[2] / "agentvault_teg_layer_mvp" / "src" / "teg_core_service" / "core",
                 pathlib.Path("/agentvault_teg_layer_mvp/src/teg_core_service/core"),
                 pathlib.Path("/w/teg_src/teg_core_service/core")):
        if (cand / "internal_auth.py").is_file():
            return cand
    return None


def _named_paths() -> set:
    found = set()
    for folder in ("routers", "services", "background_tasks", "core"):
        for f in sorted((REG / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(node, ast.JoinedStr):
                    said = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    said = node.value
                else:
                    continue
                if " " not in said:          # an address: a sentence that names a route has spaces
                    found |= {"/api/v1" + m for m in re.findall(r"/admin/fx/[a-z_]+(?:/(?:[a-z_]+|\{\}))*", said)}
    return found


def _assigned(tree: ast.AST, name: str) -> ast.expr:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name for t in node.targets):
            return node.value
    raise AssertionError(f"the ledger's source names no {name}")


def test_the_registry_names_no_exchange_path_this_list_does_not_hold():
    assert _named_paths() == {path for _m, path in ASKED_OF_ANOTHER} | OWN_ONLY


def test_another_networks_ledger_lets_a_peer_ask_every_one_of_them():
    core = _teg_core()
    if core is None:
        pytest.skip("the TEG's source is not mounted here (CI: /w/teg_src; image runs: /agentvault_teg_layer_mvp): NOT MEASURED")
    default = ast.literal_eval(_assigned(ast.parse((core / "internal_auth.py").read_text(encoding="utf-8")), "_PEER_ADMIN_ROUTES_DEFAULT"))
    peers = {tuple(item.strip().split(" ", 1)) for item in default.split(",")}
    partner = set(ast.literal_eval(_assigned(ast.parse((core / "fx_peers.py").read_text(encoding="utf-8")), "FX_ROUTES").args[0]))
    assert not ASKED_OF_ANOTHER - peers, f"a peer of the same root is refused: {sorted(ASKED_OF_ANOTHER - peers)}"
    assert not ASKED_OF_ANOTHER - partner, f"a partner root's network is refused: {sorted(ASKED_OF_ANOTHER - partner)}"
