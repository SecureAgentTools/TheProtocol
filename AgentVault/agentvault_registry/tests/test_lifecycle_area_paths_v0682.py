"""V0682 82-SR (Guild gwo_a5907d9007a529cc272967de; backlog gwo_1f36cfb2, the maintainer's room seq 6338): a batch's tester areas come from its diff.

Each area of the MCP tester's map (api_tests/contracts/lifecycle_areas.py) names the source files whose change it proves, by path globs, and SHARED_PATHS names
the files every area proves (the models, the app, the migrations, the MCP dispatch, the TEG, the flow itself): a change there runs the whole flow. `select`
turns a diff into the areas to run, and lists every changed path it did not turn into an area (shared, unclaimed, outside), never dropping one. A line of a
lifecycle's own code (its LIFECYCLES entry or its runner) selects that lifecycle's area alone; any other line of a tester module is shared.

Pinned here: every source module of the registry, and every module the MCP flow imports, is claimed (the ratchet: a new module is placed in the commit that adds
it); every glob names a file; shared files run every area; a claimed path runs its areas only; tests, docs, the console and other components run nothing and
are listed; the line rule on the real lifecycle modules; and the module loads with the standard library alone (the stack's run_scope.py reads it from git at
the diff's newer commit). RED before 82-SR: the map named no path.
"""
from __future__ import annotations

import ast
import os
import pathlib
import sys
import types

import pytest

from agentvault_registry.api_tests.contracts import lifecycle_areas as A

PKG_DIR = pathlib.Path(A.__file__).resolve().parents[2]          # .../agentvault_registry (the package)
P = A.PKG                                                        # the package's path in the repository


def _source_modules():
    """Every .py of the package outside the console tree and the testers, as repository paths."""
    out = []
    for root, dirs, files in os.walk(PKG_DIR):
        rel = pathlib.Path(root).relative_to(PKG_DIR).as_posix()
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "static") and not (rel == "." and d == "api_tests")]
        for f in files:
            if f.endswith(".py"):
                out.append(P + (f if rel == "." else f"{rel}/{f}"))
    return sorted(out)


def _flow_closure():
    """The tester modules the MCP lifecycle flow imports (and run_areas), followed through every import of the package's api_tests, as repository paths."""
    start = ["api_tests/categories/flow_mcp_lifecycle/test_flow_mcp_lifecycle.py", "api_tests/categories/flow_mcp_lifecycle/__init__.py",
             "api_tests/contracts/mcp_lifecycles.py", "api_tests/run_areas.py", "api_tests/contracts/lifecycle_areas.py"]
    seen, todo = set(), list(start)

    def resolve(mod):
        rel = mod[len("agentvault_registry."):].replace(".", "/")
        for cand in (rel + ".py", rel + "/__init__.py"):
            if (PKG_DIR / cand).exists():
                return cand
        return None
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        tree = ast.parse((PKG_DIR / f).read_text(encoding="utf-8"))
        pkg = ("agentvault_registry/" + os.path.dirname(f)).replace("/", ".")
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.ImportFrom):
                parts = pkg.split(".")
                base = ".".join(parts[:len(parts) - (node.level - 1)] + ([node.module] if node.module else [])) if node.level else (node.module or "")
                mods += [base] + [f"{base}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                mods += [a.name for a in node.names]
            for m in mods:
                if m.startswith("agentvault_registry.api_tests"):
                    r = resolve(m)
                    if r and r not in seen:
                        todo.append(r)
    return sorted(P + f for f in seen)


def _text(path):
    return (PKG_DIR / path[len(P):]).read_text(encoding="utf-8")


# ── the ratchet ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_every_source_module_of_the_registry_is_shared_or_claimed_by_an_area():
    mods = _source_modules()
    assert len(mods) > 700, f"the walk found {len(mods)} modules: the walk is wrong, not the map"
    loose = [m for m in mods if not A.is_shared(m) and not A.claims(m)]
    assert loose == [], ("source modules no area claims (place each in lifecycle_areas: an area's paths, or SHARED_PATHS when every area "
                         f"proves it): {loose}")


def test_every_module_the_mcp_flow_imports_is_shared_claimed_or_a_lifecycle_module():
    mods = _flow_closure()
    assert len(mods) > 40, f"the flow's imports read as {len(mods)} modules: the reader is wrong, not the map"
    loose = [m for m in mods if not A.is_shared(m) and not A.claims(m) and A.lifecycle_spans(_text(m)) is None]
    assert loose == [], f"tester modules the flow imports that no area claims and that define no lifecycle: {loose}"


def test_CONTROL_a_module_no_area_claims_runs_every_area_and_is_listed():
    ghost = P + "routers/zz_a_module_nobody_placed.py"
    assert not A.is_shared(ghost) and A.claims(ghost) == [] and A.is_source_module(ghost)
    s = A.select({ghost: [(1, 3)]})
    assert s.unclaimed == [ghost] and s.every and s.areas == list(A.ALL_IDS)


def test_every_glob_of_the_package_names_a_file_of_this_tree():
    files = set()
    for root, dirs, names in os.walk(PKG_DIR):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "static")]
        rel = pathlib.Path(root).relative_to(PKG_DIR).as_posix()
        files |= {P + (n if rel == "." else f"{rel}/{n}") for n in names}
    globs = [("shared", g) for g in A.SHARED_PATHS] + [(a.id, g) for a in A.AREAS for g in a.paths]
    # the globs over the rest of the repository are pinned below: this suite runs where only the package is (CI stages part of the repository)
    dead = [(who, g) for who, g in globs if g.startswith(P) and not any(A.matches(f, [g]) for f in files)]
    assert len(globs) > 150, f"the map holds {len(globs)} globs (184 at V0682): it was emptied, not checked"
    assert dead == [], f"globs that name no file (a typo claims nothing): {dead}"



def test_the_modules_the_other_v0682_orders_bring_are_placed_before_they_arrive():
    """V0682 cut 2 merges three branches beside this map that add source modules. Each has its place here before it arrives, so the ratchet above
    holds at the cut: regulator_writes in the area of core/federation_auth (11), the switch tree in the area of routers/admin_health (13), and the
    hold service with its expiry worker shared (16 importers over nine areas: a change there runs the whole flow)."""
    for rel, areas in {"core/regulator_writes.py": ["11"], "services/switch_manifest.py": ["13"], "services/switch_tree.py": ["13"]}.items():
        assert not A.is_shared(P + rel) and A.claims(P + rel) == areas, (rel, A.claims(P + rel))
        assert A.select({P + rel: None}).areas == areas, rel
    for rel in ("services/funds_hold.py", "background_tasks/funds_hold_expiry.py"):
        s = A.select({P + rel: None})
        assert A.is_shared(P + rel) and s.shared == [P + rel] and s.every and s.areas == list(A.ALL_IDS), rel

# Each glob over the rest of the repository, with a tracked file it must name (read from the checkout when the glob was written).
ROOT_SAMPLES = {
    "agentvault_registry/alembic/**": "agentvault_registry/alembic/env.py",
    "agentvault_registry/alembic.ini": "agentvault_registry/alembic.ini",
    "agentvault_registry/Dockerfile": "agentvault_registry/Dockerfile",
    "agentvault_registry/requirements*.txt": "agentvault_registry/requirements.txt",
    "agentvault_registry/constraints-*.txt": "agentvault_registry/constraints-network.txt",
    "agentvault_registry/pyproject.toml": "agentvault_registry/pyproject.toml",
    "agentvault_registry/gunicorn_conf.py": "agentvault_registry/gunicorn_conf.py",
    "agentvault_registry/config/**": "agentvault_registry/config/operator_switches.json",
    "agentvault_library/src/**": "agentvault_library/src/agentvault/__init__.py",
    "agentvault_library/pyproject.toml": "agentvault_library/pyproject.toml",
    "agentvault_teg_layer_mvp/src/**": "agentvault_teg_layer_mvp/src/teg_core_service/main.py",
    "agentvault_teg_layer_mvp/alembic/**": "agentvault_teg_layer_mvp/alembic/env.py",
    "agentvault_teg_layer_mvp/alembic.ini": "agentvault_teg_layer_mvp/alembic.ini",
    "agentvault_teg_layer_mvp/Dockerfile": "agentvault_teg_layer_mvp/Dockerfile",
    "agentvault_teg_layer_mvp/requirements*.txt": "agentvault_teg_layer_mvp/requirements.txt",
    "agentvault_teg_layer_mvp/constraints*.txt": "agentvault_teg_layer_mvp/constraints.txt",
    "agentvault_teg_layer_mvp/pyproject.toml": "agentvault_teg_layer_mvp/pyproject.toml",
    "agentvault_teg_layer_mvp/gunicorn_conf.py": "agentvault_teg_layer_mvp/gunicorn_conf.py",
    "agentvault_circuit_registry/**": "agentvault_circuit_registry/circuits/proof_of_reputation/v1.0/circuit.json",
}


def test_every_glob_over_the_rest_of_the_repository_names_its_sample():
    root = sorted({g for g in A.SHARED_PATHS + tuple(g for a in A.AREAS for g in a.paths) if not g.startswith(P)})
    assert root == sorted(ROOT_SAMPLES), "a glob over the rest of the repository was added or removed: pin it here with a file it names"
    assert [g for g, f in ROOT_SAMPLES.items() if not A.matches(f, [g])] == []
    # the image's build and the TEG run every area; the circuits run the attestations' area; the registry's other files (its scripts, its docs) nothing
    assert A.select({"agentvault_teg_layer_mvp/src/teg_core_service/main.py": [(1, 1)]}).every
    assert A.select({"agentvault_registry/constraints-network.txt": [(1, 1)]}).every
    assert A.select({"agentvault_circuit_registry/crs/bn254_g1.dat": None}).areas == ["12"]
    s = A.select({"agentvault_registry/scripts/gen_reference_docs.py": [(1, 1)], "agentvault_registry/openapi.yaml": None})
    assert s.areas == [] and len(s.outside) == 2


# ── what a change selects ───────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", [
    P + "models.py", P + "main.py", P + "security.py", P + "mcp/server.py", P + "routers/auth.py",
    "agentvault_registry/alembic/versions/0308_conversation_copy_once.py", "agentvault_teg_layer_mvp/src/teg_core_service/api/v1/endpoints_token.py",
    P + "api_tests/categories/flow_mcp_lifecycle/test_flow_mcp_lifecycle.py",
])
def test_a_shared_file_runs_every_area_and_is_listed_as_shared(path):
    s = A.select({path: [(10, 12)]})
    assert s.shared == [path] and s.every and s.areas == list(A.ALL_IDS)
    assert s.why == {} and s.unclaimed == [] and s.outside == []


def test_a_claimed_path_runs_its_areas_and_nothing_else():
    s = A.select({P + "services/chat_federation.py": [(5, 9)], P + "routers/organizations.py": None})
    assert s.areas == ["5", "6"] and not s.every
    assert s.why == {"5": [P + "services/chat_federation.py"], "6": [P + "routers/organizations.py"]}
    # a path two areas claim runs both
    s = A.select({P + "services/guild_escrow.py": [(1, 1)]})
    assert s.areas == ["3", "6"]
    # the release's version line selects the areas that read the registry's identity, not every area
    s = A.select({P + "core/registry_identity.py": [(69, 69)]})
    assert s.areas == ["2", "8", "11"] and not s.every


def test_tests_docs_the_console_and_other_components_run_nothing_and_are_listed():
    paths = ["agentvault_registry/tests/test_chat_copy_once_v0682_db.py", "README.md", "agentvault_cli/src/agentvault_cli/main.py",
             P + "static/new_registry_frontend/src/views/pocket/PocketOurStateThread.vue", P + "api_tests/categories/flow_governance/test_x.py",
             ".forgejo/workflows/ci.yml"]
    s = A.select({p: None for p in paths})
    assert s.areas == [] and not s.every and s.outside == sorted(paths)
    # beside a claimed path they change nothing about its areas
    s = A.select({**{p: None for p in paths}, P + "routers/governance.py": [(3, 3)]})
    assert s.areas == ["12"] and len(s.outside) == len(paths)


def test_every_changed_path_is_listed_exactly_once():
    changes = {P + "models.py": [(1, 1)], P + "routers/chat.py": [(2, 2)], P + "routers/zz_nobody.py": [(1, 1)], "docs/x.md": None}
    s = A.select(changes)
    listed = s.shared + s.unclaimed + s.outside + [r for v in s.why.values() for r in v]
    assert sorted(listed) == sorted(changes)


# ── the lines of a lifecycle module ────────────────────────────────────────────────────────────────────────────────────────────

ML = A.CONTRACTS + "mcp_lifecycles.py"


def _span_of(text, lifecycle, *, runner):
    spans = [s for s in A.lifecycle_spans(text) if s.lifecycles == (lifecycle,)]
    tree = ast.parse(text)
    defs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    want = [s for s in spans if (s.first <= defs[runner].lineno <= s.last)]
    entry = [s for s in spans if not (s.first <= defs[runner].lineno <= s.last)]
    assert want and entry, (lifecycle, spans)
    return want[0], entry[0]


def test_a_line_of_a_lifecycles_runner_or_entry_runs_its_area_alone():
    text = _text(ML)
    runner, entry = _span_of(text, "webhook_full_crud", runner="lifecycle_webhook_full_crud")
    mid = (runner.first + runner.last) // 2
    s = A.select({ML: [(mid, mid)]}, {ML: text})
    assert s.areas == ["10"] and s.why == {"10": [f"{ML}: webhook_full_crud"]} and s.shared == []
    s = A.select({ML: [(entry.first, entry.first)]}, {ML: text})
    assert s.areas == ["10"]
    # one hunk across two lifecycles' runners runs both areas
    chat = A.CONTRACTS + "earned_ad_chat_tools.py"
    ctext = _text(chat)
    cspan = next(sp for sp in A.lifecycle_spans(ctext) if sp.last - sp.first > 3)
    s = A.select({ML: [(mid, mid)], chat: [(cspan.first + 1, cspan.first + 1)]}, {ML: text, chat: ctext})
    assert s.areas == ["5", "10"]


def test_any_other_line_of_a_lifecycle_module_is_shared_and_the_whole_module_too():
    text = _text(ML)
    imports = next(n.lineno for n in ast.parse(text).body if isinstance(n, (ast.Import, ast.ImportFrom)))
    s = A.select({ML: [(imports, imports)]}, {ML: text})
    assert s.every and s.shared == [f"{ML}: 1 line(s) outside every lifecycle"]
    s = A.select({ML: None}, {ML: text})
    assert s.every and s.shared == [f"{ML}: the whole module"]
    # without its text the module cannot be read by lines: it is a tester module of the flow, so every area proves it
    s = A.select({ML: [(imports, imports)]})
    assert s.every and s.shared == [f"{ML}: the whole module (no text given to read its lines)"]
    # a change with no changed line (a mode change) is the whole module, never nothing
    s = A.select({ML: []}, {ML: text})
    assert s.every and s.shared == [f"{ML}: the whole module"]


def test_a_new_lifecycle_module_runs_its_lifecycles_area_for_its_own_lines_and_every_area_for_the_rest():
    path = A.CONTRACTS + "earned_zz_new.py"
    text = ("from typing import Any\n"                                   # 1
            "\n"
            "async def lifecycle_a(c: Any) -> None:\n"                   # 3
            "    await c.call('theprotocol_sendChatMessage')\n"         # 4
            "\n"
            "LIFECYCLES = [\n"                                           # 6
            "    {\"name\": \"earn_chat_approvals\", \"runner\": lifecycle_a},\n"   # 7
            "]\n")
    spans = A.lifecycle_spans(text)
    assert sorted((s.first, s.last, s.lifecycles) for s in spans) == [(3, 4, ("earn_chat_approvals",)), (7, 7, ("earn_chat_approvals",))]
    assert A.select({path: [(3, 4), (7, 7)]}, {path: text}).areas == ["5"]
    assert A.select({path: [(1, 8)]}, {path: text}).every
    # a lifecycle no area names is unclaimed: every area runs, and it is named
    ghost = text.replace("earn_chat_approvals", "earned_nobody_placed")
    s = A.select({path: [(4, 4)]}, {path: ghost})
    assert s.every and s.unclaimed == [f"{path}: lifecycle earned_nobody_placed (no area names it)"]


def test_a_deletion_between_two_lines_of_a_runner_runs_its_area():
    text = _text(ML)
    runner, _entry = _span_of(text, "webhook_full_crud", runner="lifecycle_webhook_full_crud")
    s = A.select({ML: [(runner.first + 1, runner.first + 2)]}, {ML: text})
    assert s.areas == ["10"]


def test_a_module_that_defines_no_lifecycle_has_no_spans():
    assert A.lifecycle_spans(_text(A.CONTRACTS + "earned_fixtures.py")) is None
    assert A.lifecycle_spans(_text(A.CONTRACTS + "earned_admin_dev.py")) is None      # the aggregator: starred lists, no entries of its own
    assert A.lifecycle_spans("def (:\n") is None
    spans = A.lifecycle_spans(_text(ML))
    assert spans and len({s.lifecycles for s in spans}) >= 70


# ── the map at a commit ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_map_loads_with_the_standard_library_alone():
    src = pathlib.Path(A.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module and not n.level}
    assert mods <= set(sys.stdlib_module_names) | {"__future__"}, sorted(mods - set(sys.stdlib_module_names))
    # loaded as the stack loads it (the text of a commit, in a module of its own), it selects as the import does
    mod = types.ModuleType("lifecycle_areas_at_commit")
    sys.modules[mod.__name__] = mod
    try:
        exec(compile(src, "lifecycle_areas.py@commit", "exec"), mod.__dict__)
        got = mod.select({P + "routers/chat.py": [(1, 1)], P + "models.py": None}).as_dict()
    finally:
        del sys.modules[mod.__name__]
    assert got == A.select({P + "routers/chat.py": [(1, 1)], P + "models.py": None}).as_dict()
    assert got["every"] is True and got["shared"] == [P + "models.py"] and got["why"] == {"5": [P + "routers/chat.py"]}


def test_glob_forms():
    rx = lambda g: A._rx(g)  # noqa: E731
    assert rx("routers/chat*.py").match("routers/chat_inbox.py") and not rx("routers/chat*.py").match("routers/sub/chat.py")
    assert rx("crud/**").match("crud/a/b.py") and rx("a/**/b.py").match("a/b.py") and rx("a/**/b.py").match("a/x/y/b.py")
    assert rx("{routers,services}/x.py").match("services/x.py") and not rx("{routers,services}/x.py").match("core/x.py")
    assert rx("Routers/X.py").match("routers/x.py"), "case is ignored: a broader match only runs more"
    assert not rx("a.py").match("aXpy"), "a dot is a dot"
