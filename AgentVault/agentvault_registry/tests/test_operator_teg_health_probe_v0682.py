"""V0682 82-S4: an operator registry's stack health asks its TEG where the registry reaches it (TEG_LAYER_URL).

From this release the operator bundle's TEG binds a unix socket and answers only through its nginx-teg (the bundle's
TEG_LAYER_URL is https://nginx-teg:8443). The operator branch of /api/v1/stack-health asked a literal,
http://teg-layer:8080/health: with the TEG on its socket nothing answers there, so the operator's own stack health and
its public status page would read its TEG down while it serves. A frame's spine tiles have asked ${TEG_LAYER_URL}/health
since §OPDIST (test_spine_probe_addresses); the operator's TEG tile now does the same through
core/operator_compose.operator_teg_health_url, and an older bundle (TEG_LAYER_URL http://teg-layer:8080) is asked
exactly as before.
RED on 5a718c694 (this order's tip before the change): the helper does not exist and the tile carries the literal;
the control (the Registry tile) passes on both trees.
"""
import ast
import pathlib

import pytest

from agentvault_registry.core import operator_compose as oc

_MAIN = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "main.py"


@pytest.mark.parametrize("value", ["https://nginx-teg:8443", "https://nginx-teg:8443/", "  https://nginx-teg:8443  "])
def test_the_tile_asks_the_terminator_the_registry_dials(value):
    assert oc.operator_teg_health_url({"TEG_LAYER_URL": value}) == "https://nginx-teg:8443/health"


@pytest.mark.parametrize("env", [{"TEG_LAYER_URL": "http://teg-layer:8080"}, {}, {"TEG_LAYER_URL": ""},
                                 {"TEG_LAYER_URL": "   "}, {"TEG_LAYER_URL": None}])
def test_an_older_bundle_is_asked_as_before(env):
    assert oc.operator_teg_health_url(env) == "http://teg-layer:8080/health"


def test_the_process_environment_is_read_when_no_env_is_given(monkeypatch):
    monkeypatch.setenv("TEG_LAYER_URL", "https://nginx-teg:8443")
    assert oc.operator_teg_health_url() == "https://nginx-teg:8443/health"
    monkeypatch.delenv("TEG_LAYER_URL")
    assert oc.operator_teg_health_url() == "http://teg-layer:8080/health"


def test_the_api_base_is_not_the_tiles_address():
    # TEG_API_BASE_URL is the registry's API client's address; the tile follows TEG_LAYER_URL, as a frame's spine does
    env = {"TEG_API_BASE_URL": "https://nginx-teg:8443", "TEG_LAYER_URL": "http://teg-layer:8080"}
    assert oc.operator_teg_health_url(env) == "http://teg-layer:8080/health"


def _dicts(node):
    return [d for d in ast.walk(node) if isinstance(d, ast.Dict)]


def _named(d):
    return {k.value: v for k, v in zip(d.keys, d.values) if isinstance(k, ast.Constant)}


def _operator_branch():
    """The `if _is_federated_operator:` branch of stack health that lists the operator's own tiles."""
    tree = ast.parse(_MAIN.read_text(encoding="utf-8"))
    hits = []
    for n in ast.walk(tree):
        if isinstance(n, ast.If) and isinstance(n.test, ast.Name) and n.test.id == "_is_federated_operator":
            body = ast.Module(body=n.body, type_ignores=[])
            if any(isinstance(_named(d).get("name"), ast.Constant) and _named(d)["name"].value == "TEG Layer"
                   for d in _dicts(body)):
                hits.append(body)
    assert len(hits) == 1, f"{len(hits)} operator branches listing a 'TEG Layer' tile (want 1)"
    return hits[0]


def _tile(branch, name):
    for d in _dicts(branch):
        pairs = _named(d)
        if isinstance(pairs.get("name"), ast.Constant) and pairs["name"].value == name:
            return pairs
    raise AssertionError(f"no {name!r} tile in the operator branch")


def test_the_operator_teg_tile_asks_operator_teg_health_url():
    branch = _operator_branch()
    imports = {a.asname or a.name: (n.module, a.name) for n in ast.walk(branch) if isinstance(n, ast.ImportFrom)
               for a in n.names}
    url = _tile(branch, "TEG Layer")["url"]
    assert isinstance(url, ast.Call) and isinstance(url.func, ast.Name), f"the TEG tile's address: {ast.unparse(url)}"
    assert imports.get(url.func.id) == ("core.operator_compose", "operator_teg_health_url"), imports
    assert "_os_sh.environ" in ast.unparse(url), "the tile must read the registry's own environment"


def test_control_the_registry_tile_is_unchanged():
    assert ast.literal_eval(_tile(_operator_branch(), "Registry")["url"]) == "http://localhost:8000/health"
