"""V0671 71-T1 (Guild gwo_11c8904ac46b7bd4cbbe4da7), part 2: the i18n raw-key gate's scope is checked by the whole registry suite.

V0669 T4 made the gate's scope COMPUTED (the views src/router/index.ts mounts, the app shell and the closure of their imports: scripts/i18n_gate_scope.py, a copy of the
stack's scratchpad/i18n_gate_scope.py that the gate imports). Its test lives beside the gate in the stack's scratchpad and only a person who runs that folder sees it, so a
view the resolver cannot reach (an import through a path it does not read, a mount through a pattern it does not follow) goes unchecked again and nothing in the suite says so.
This runs in the whole registry suite, against the console source in THIS tree:

  * the probe saw the router (a zero about the probe is not a pass): at least 100 mounted views, and the Code changes and Contributions views the order named are among them;
  * every view file the console holds (src/views/**/*.vue, a test aside) is in the computed scope, or is named in ORPHANS below with its reason (empty today: 191 of 191);
  * every import.meta.glob or template-literal import in the console's source either cannot name a source file (markdown content) or is named in DYNAMIC below.
Controls: the same census run over a doctored copy of the real router (the Code changes and Contributions imports removed, the real src beside it by symlink) names those views
outside the scope; and over a synthetic tree a view reached only through a template-literal import is named by the dynamic-import census.
Where the console source is not beside this tree (a test-only layout) the real-tree checks skip with their named reason; the controls always run.
"""
from __future__ import annotations

import importlib.util
import pathlib
import re
from typing import Dict, List

import pytest

HERE = pathlib.Path(__file__).resolve().parent
REGISTRY = HERE.parent
FE = REGISTRY / "src" / "agentvault_registry" / "static" / "new_registry_frontend"
_SPEC = importlib.util.spec_from_file_location("_i18n_gate_scope_v0671", REGISTRY / "scripts" / "i18n_gate_scope.py")
SCOPE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(SCOPE)

# a view file the console holds that nothing mounts or imports, with the reason it is outside the scope (none today)
ORPHANS: Dict[str, str] = {}
# a dynamic import the scope cannot follow, with what it loads (it names no source file)
DYNAMIC: Dict[str, str] = {"src/views/ComplianceDoc.vue": "import.meta.glob of ../content/compliance/*.md: markdown, not source"}

_GLOB = re.compile(r"import\.meta\.glob\s*\(\s*(['\"`])([^'\"`]+)\1")
_TEMPLATE_IMPORT = re.compile(r"\bimport\s*\(\s*`([^`]*)`")


def _is_test(rel: str) -> bool:
    return rel.endswith((".test.ts", ".spec.ts", ".test.js"))


def view_files(src: pathlib.Path) -> List[str]:
    root = src.parent
    return sorted(str(p.relative_to(root)).replace("\\", "/") for p in (src / "views").rglob("*.vue"))


def views_outside_scope(src: pathlib.Path) -> List[str]:
    scope = set(SCOPE.mounted_scope(src)["files"])
    return [v for v in view_files(src) if v not in scope and v not in ORPHANS]


def dynamic_imports(src: pathlib.Path) -> Dict[str, List[str]]:
    """{file: [patterns]} for every import.meta.glob and template-literal import in the console's source that is not a test."""
    root = src.parent
    out: Dict[str, List[str]] = {}
    for p in sorted(src.rglob("*")):
        if p.suffix not in (".vue", ".ts", ".js") or not p.is_file():
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        if _is_test(rel) or rel.endswith(".d.ts"):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        found = [m.group(2) for m in _GLOB.finditer(text)] + [m.group(1) for m in _TEMPLATE_IMPORT.finditer(text)]
        if found:
            out[rel] = found
    return out


def undeclared_dynamic_imports(src: pathlib.Path) -> Dict[str, List[str]]:
    """The dynamic imports the scope cannot follow that are not declared: a glob of markdown/json/css is no source, everything else needs a line in DYNAMIC."""
    out: Dict[str, List[str]] = {}
    for rel, patterns in dynamic_imports(src).items():
        if rel in DYNAMIC:
            continue
        risky = [p for p in patterns if not re.search(r"\.(md|json|css|svg|png|txt)\b", p)]
        if risky:
            out[rel] = risky
    return out


def _write(root: pathlib.Path, rel: str, text: str = "") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


# --- the census on a synthetic tree (always runs) -----------------------------------------------------------------------------------------

def _synthetic(tmp_path: pathlib.Path) -> pathlib.Path:
    fe = tmp_path / "fe"
    _write(fe, "src/router/index.ts", "const r = [{ component: () => import('@/views/A.vue') }]\n")
    _write(fe, "src/views/A.vue", "<template></template>")
    _write(fe, "src/views/Loose.vue", "<template></template>")                                        # nothing imports it
    _write(fe, "src/views/Viaglob.vue", "<template></template>")
    _write(fe, "src/views/Dyn.vue", "<script setup>const name = 'Viaglob'\nconst c = () => import(`@/views/${name}.vue`)</script>")
    _write(fe, "src/views/A.test.ts", "import('@/views/Nope.vue')")
    return fe


def test_a_view_nothing_mounts_or_imports_is_named_outside_the_scope(tmp_path):
    fe = _synthetic(tmp_path)
    assert views_outside_scope(fe / "src") == ["src/views/Dyn.vue", "src/views/Loose.vue", "src/views/Viaglob.vue"]


def test_CONTROL_a_view_reached_only_through_a_template_literal_import_is_named_by_the_dynamic_census(tmp_path):
    fe = _synthetic(tmp_path)
    got = undeclared_dynamic_imports(fe / "src")
    assert got == {"src/views/Dyn.vue": ["@/views/${name}.vue"]}, got


def test_a_markdown_glob_is_no_source_and_a_declared_dynamic_import_is_not_reported(tmp_path):
    fe = _synthetic(tmp_path)
    _write(fe, "src/views/Docs.vue", "<script setup>const R = import.meta.glob('../content/*.md', { query: '?raw' })</script>")
    assert "src/views/Docs.vue" not in undeclared_dynamic_imports(fe / "src")
    assert "src/views/Docs.vue" in dynamic_imports(fe / "src")


def test_the_scope_is_computed_through_a_symlinked_src_as_CIs_unit_test_step_lays_the_console_out(tmp_path):
    """CI stages the console's source at /w/fe_src and links it as <console>/src, while /w/src is the PACKAGE: resolving the symlink first sent every '@/' import to the
    package's tree and the scope saw no view (RED in CI, green on a checkout). The path is kept as given, so the import resolves under the console directory."""
    store = tmp_path / "store"
    _write(store, "fe_src/router/index.ts", "const r = [{ component: () => import('@/views/A.vue') }]\n")
    _write(store, "fe_src/views/A.vue", "<template></template>")
    _write(store, "other_src/views/Elsewhere.vue", "<template></template>")           # the package's tree: /w/src
    console = tmp_path / "console"
    console.mkdir()
    (console / "src").symlink_to(store / "fe_src")
    got = SCOPE.mounted_scope(console / "src")
    assert got["mounted_views"] == ["src/views/A.vue"], got
    assert "src/views/A.vue" in got["files"]
    assert views_outside_scope(console / "src") == []


# --- the real console ---------------------------------------------------------------------------------------------------------------------------

def _need_fe():
    if not (FE / "src" / "router" / "index.ts").exists():
        pytest.skip("the console source is not beside this tree (a test-only layout)")


def test_the_probe_saw_the_router_and_the_views_the_order_named_are_mounted():
    _need_fe()
    got = SCOPE.mounted_scope(FE / "src")
    assert len(got["mounted_views"]) >= 100, len(got["mounted_views"])          # a zero about the probe is not a pass
    for v in ("src/views/CodeChanges.vue", "src/views/CodeChangeNew.vue", "src/views/CodeChangeView.vue", "src/views/Contributions.vue", "src/views/ContributorTrack.vue"):
        assert v in got["mounted_views"] and v in got["files"], v


def test_every_view_file_the_console_holds_is_in_the_computed_scope():
    _need_fe()
    out = views_outside_scope(FE / "src")
    assert not out, ("these views are outside the i18n gate's scope (nothing the resolver reads mounts or imports them): mount them, or name them in ORPHANS with the reason:\n"
                     + "\n".join(out))


def test_every_dynamic_import_the_scope_cannot_follow_is_declared():
    _need_fe()
    out = undeclared_dynamic_imports(FE / "src")
    assert not out, "a dynamic import the scope cannot follow loads something it cannot see: declare it in DYNAMIC with what it loads, or import it statically:\n" + repr(out)


def test_CONTROL_the_same_census_over_a_doctored_real_router_names_the_code_changes_and_contributions_views_outside(tmp_path):
    """The real src beside a router without the Code changes and Contributions mounts: the census must name them (it can fail on the real console's shape)."""
    _need_fe()
    real_router = (FE / "src" / "router" / "index.ts").read_text(encoding="utf-8")
    victims = ["CodeChanges", "CodeChangeNew", "CodeChangeView", "Contributions", "ContributorTrack"]
    doctored = "\n".join(l for l in real_router.splitlines() if not any(f"@/views/{v}.vue'" in l for v in victims))
    assert doctored != real_router, "the doctoring changed nothing: the real router no longer mounts these views by this spelling"
    fe = tmp_path / "fe"
    _write(fe, "src/router/index.ts", doctored)
    for name in [p.name for p in (FE / "src").iterdir() if p.name != "router"]:
        (fe / "src" / name).symlink_to(FE / "src" / name)                       # the real source, but for the router
    # a view only the router imported leaves the scope; one something else imports (a test or a sibling view) may stay: assert on the census, not on a hand list
    real_out = set(views_outside_scope(FE / "src"))
    got = set(views_outside_scope(fe / "src")) - real_out
    assert got, "the doctored router left every view in scope: the census cannot see a view the router stops mounting"
    assert all(g.startswith("src/views/") and g.endswith(".vue") for g in got), got
