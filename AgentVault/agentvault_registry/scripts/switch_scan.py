#!/usr/bin/env python3
"""The switch scan (V0682 82-ST): every environment name the registry and the TEG read, found in their source by AST.

The switch manifest (config/switches.json) declares each name: a switch, with what it needs to work, or a plain setting
in its bulk `config` list. tests/test_switch_manifest_v0682.py compares this scan with the manifest both ways; the same
scan backfills a new name into the manifest (--backfill), keeping every hand-written field of the names already there.

    python3 scripts/switch_scan.py              # the counts, and the drift both ways (report only: exit 0)
    python3 scripts/switch_scan.py --strict     # the same, exit 1 on any drift
    python3 scripts/switch_scan.py --backfill   # declare the undeclared names in config/switches.json, and fill each
                                                # entry's catalog key, scope, profiles and retired mark from their lists

What counts as a read (the stack's scripts/flagmap/flagmap.py rules, widened where that map was blind):
  - os.getenv / os.environ.get / environ.get / os.environ[...] / os.environ.setdefault / "X" in os.environ, and .get()
    on any expression that names os.environ (`(env if env is not None else os.environ).get("X")`);
  - the network profile's knob accessors, and every function of the scanned tree whose first parameter it passes to
    one of the reads above (an env helper such as _switch or _env_bool is found from its own body, never from a list);
  - a constant name: a module-level string (`SWITCH = "X"; os.getenv(SWITCH)`), or a loop over a module-level tuple of
    strings (`for n in NAMES: os.getenv(n)`);
  - a row of a module-level table of strings (`NAMES = {key: "X"}; os.getenv(NAMES[key])`, or a local name the row was
    given to first): every name the table holds, since any of its rows may be the one read;
  - every field of a pydantic BaseSettings class (case-insensitive: the field name upper-cased) and its alias strings.
A name built at runtime (an f-string, a parameter) is listed as a dynamic site, never guessed.
Standard library only, so the check runs with nothing installed.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Set, Tuple

ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{2,}$")
KNOB_ACCESSORS = {"knob", "bool_knob", "int_knob", "money_knob", "knob_source"}
ENV_CALLS = {"os.getenv", "getenv", "environ.get", "os.environ.get", "environ.setdefault", "os.environ.setdefault"}
SKIP_DIRS = {"static", "__pycache__", "tests", "node_modules"}

HERE = os.path.dirname(os.path.abspath(__file__))
AVR = os.path.dirname(HERE)
REGISTRY_SRC = os.path.join(AVR, "src", "agentvault_registry")
MANIFEST = os.path.join(AVR, "config", "switches.json")
CATALOG_FILE = os.path.join(REGISTRY_SRC, "services", "env_catalog.py")       # the env catalog's entries
OPERATOR_LIST = os.path.join(AVR, "config", "operator_switches.json")          # the operator switch list


def teg_src_candidates() -> List[str]:
    """Where the TEG's source is: beside the registry in a checkout, or where CI stages it (/w/teg_src)."""
    return [os.path.join(os.path.dirname(AVR), "agentvault_teg_layer_mvp", "src", "teg_core_service"),
            "/agentvault_teg_layer_mvp/src/teg_core_service", "/w/teg_src/teg_core_service", "/w/teg_src"]


def teg_src() -> Optional[str]:
    for c in teg_src_candidates():
        if os.path.isfile(os.path.join(c, "main.py")):
            return c
    return None


def _files(root: str) -> Iterable[Tuple[str, str]]:
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for fn in sorted(files):
            if fn.endswith(".py"):
                p = os.path.join(d, fn)
                yield p, os.path.relpath(p, root)


def _dotted(f: ast.AST) -> str:
    if isinstance(f, ast.Attribute):
        v = f.value
        head = v.id + "." if isinstance(v, ast.Name) else (v.attr + "." if isinstance(v, ast.Attribute) else "")
        return head + f.attr
    if isinstance(f, ast.Name):
        return f.id
    return ""


def _names_environ(node: ast.AST) -> bool:
    """The expression mentions os.environ (or a bare environ)."""
    return any((isinstance(n, ast.Attribute) and n.attr == "environ") or (isinstance(n, ast.Name) and n.id == "environ")
               for n in ast.walk(node))


def _is_env_read(call: ast.Call) -> bool:
    d = _dotted(call.func)
    if d in ENV_CALLS or d.endswith(".getenv"):     # os.getenv under any alias (`import os as _os_d8`)
        return True
    f = call.func
    return isinstance(f, ast.Attribute) and f.attr in ("get", "setdefault") and _names_environ(f.value)


def _module_constants(tree: ast.Module) -> Dict[str, List[str]]:
    """Module-level NAME = "X" and NAME = ("X", "Y") / ["X", "Y"] (strings only)."""
    out: Dict[str, List[str]] = {}
    for st in tree.body:
        targets, value = [], None
        if isinstance(st, ast.Assign):
            targets, value = st.targets, st.value
        elif isinstance(st, ast.AnnAssign) and st.value is not None:
            targets, value = [st.target], st.value
        for t in targets:
            if not isinstance(t, ast.Name):
                continue
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                out[t.id] = [value.value]
            elif isinstance(value, (ast.Tuple, ast.List)) and value.elts and all(
                    isinstance(e, ast.Constant) and isinstance(e.value, str) for e in value.elts):
                out[t.id] = [e.value for e in value.elts]
    return out


def _module_tables(tree: ast.Module) -> Dict[str, List[str]]:
    """Module-level NAME = {key: "X", other: "Y"}: the strings of a table whose every value is one."""
    out: Dict[str, List[str]] = {}
    for st in tree.body:
        target = st.targets[0] if isinstance(st, ast.Assign) and len(st.targets) == 1 else getattr(st, "target", None)
        rows = getattr(st, "value", None)
        if isinstance(target, ast.Name) and isinstance(rows, ast.Dict) and rows.values and all(
                isinstance(v, ast.Constant) and isinstance(v.value, str) for v in rows.values):
            out[target.id] = [v.value for v in rows.values]
    return out


def _aliases(tree: ast.Module) -> Dict[str, str]:
    """from x import name as alias: alias -> name (so `_np_money_knob(...)` is the knob accessor it imports)."""
    return {a.asname: a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names if a.asname}


def _helpers(trees: Dict[str, ast.Module]) -> Set[str]:
    """Functions whose first parameter is passed to an env read, or to a helper already found (a helper of a helper),
    to a fixed point: their callers name an env variable."""
    found: Set[str] = set(KNOB_ACCESSORS)
    fns = []
    for tree in trees.values():
        alias = _aliases(tree)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or not fn.args.args:
                continue
            if fn.name in ("get", "setdefault", "pop", "__getitem__", "__contains__"):
                continue                            # a mapping's own method, not an env helper
            first = fn.args.args[0].arg
            if first in ("self", "cls"):
                if len(fn.args.args) < 2:
                    continue
                first = fn.args.args[1].arg
            fns.append((fn, first, alias))
    grew = True
    while grew:
        grew = False
        for fn, first, alias in fns:
            if fn.name in found:
                continue
            for n in ast.walk(fn):
                key = None
                if isinstance(n, ast.Call) and n.args:
                    last = _dotted(n.func).rsplit(".", 1)[-1]
                    if _is_env_read(n) or alias.get(last, last) in found:
                        key = n.args[0]
                elif isinstance(n, ast.Subscript) and ((isinstance(n.value, ast.Attribute) and n.value.attr == "environ")
                                                       or (isinstance(n.value, ast.Name) and n.value.id == "environ")):
                    key = n.slice
                if isinstance(key, ast.Name) and key.id == first:
                    found.add(fn.name)
                    grew = True
                    break
    return found


class _Scan(ast.NodeVisitor):
    def __init__(self, rel: str, consts: Dict[str, List[str]], helpers: Set[str], sink, dynamic: List[str],
                 alias: Optional[Dict[str, str]] = None, tables: Optional[Dict[str, List[str]]] = None):
        self.rel, self.consts, self.helpers, self.sink, self.dynamic = rel, consts, helpers, sink, dynamic
        self.alias, self.tables = alias or {}, tables or {}
        self.rows: List[Dict[str, List[str]]] = []  # per function: the local names that were given a table's row
        self.depth = 0                              # > 0 inside a function: a read per call; 0: at import
        self.fns: List[Tuple[str, str]] = []        # (function, its first parameter), innermost last
        self.loops: List[Dict[str, List[str]]] = []

    def _resolve(self, node: ast.AST) -> Optional[List[str]]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.Name):
            for scope in reversed(self.loops + self.rows):
                if node.id in scope:
                    return scope[node.id]
            return self.consts.get(node.id)
        return self._row(node)

    def _row(self, node: Optional[ast.AST]) -> Optional[List[str]]:
        """TABLE[key] or TABLE.get(key): every string of that module-level table."""
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            node = node.func
        table = node.value if isinstance(node, (ast.Subscript, ast.Attribute)) else None
        return self.tables.get(table.id) if isinstance(table, ast.Name) else None

    def visit_Assign(self, node: ast.Assign):
        if self.rows and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            row = self._row(node.value)
            if row:
                self.rows[-1][node.targets[0].id] = row
            else:
                self.rows[-1].pop(node.targets[0].id, None)
        self.generic_visit(node)

    def _record(self, key: ast.AST, line: int, how: str, default: Optional[ast.AST] = None) -> None:
        names = self._resolve(key)
        if not names:
            if isinstance(key, ast.Name) and self.fns and self.fns[-1] == (self.fns[-1][0], key.id) \
                    and self.fns[-1][0] in self.helpers:
                return                              # an env helper's own body: its callers name the variable
            self.dynamic.append(f"{self.rel}:{line} {ast.unparse(key)[:60]}")
            return
        for name in names:
            if not ENV_NAME.match(name):
                continue
            self.sink(name, f"{self.rel}:{line}", how, None if default is None else _lit(default), self.depth == 0)

    def _function(self, node):
        args = [a.arg for a in node.args.args]
        if args and args[0] in ("self", "cls"):
            args = args[1:]
        self.fns.append((getattr(node, "name", "<lambda>"), args[0] if args else ""))
        self.rows.append({})
        self.depth += 1
        self.generic_visit(node)
        self.depth -= 1
        self.rows.pop()
        self.fns.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _function

    def visit_For(self, node: ast.For):
        bound = None
        if isinstance(node.target, ast.Name):
            it = node.iter
            if isinstance(it, (ast.Tuple, ast.List)) and it.elts and all(
                    isinstance(e, ast.Constant) and isinstance(e.value, str) for e in it.elts):
                bound = {node.target.id: [e.value for e in it.elts]}
            elif isinstance(it, ast.Name) and it.id in self.consts and len(self.consts[it.id]) > 1:
                bound = {node.target.id: self.consts[it.id]}
        if bound:
            self.loops.append(bound)
        self.generic_visit(node)
        if bound:
            self.loops.pop()

    def visit_Call(self, node: ast.Call):
        if node.args:
            last = _dotted(node.func).rsplit(".", 1)[-1]
            last = self.alias.get(last, last)
            if _is_env_read(node):
                self._record(node.args[0], node.lineno, "env", node.args[1] if len(node.args) > 1 else None)
            elif last in self.helpers and isinstance(node.args[0], (ast.Constant, ast.Name)):
                names = self._resolve(node.args[0])
                if names and all(ENV_NAME.match(n) for n in names):
                    self._record(node.args[0], node.lineno, "knob" if last in KNOB_ACCESSORS else "helper",
                                 node.args[1] if len(node.args) > 1 else None)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        v = node.value                              # os.environ["X"] itself, never a slice of a value read from it
        if ((isinstance(v, ast.Attribute) and v.attr == "environ") or (isinstance(v, ast.Name) and v.id == "environ")) \
                and not isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del)):
            self._record(node.slice, node.lineno, "env")
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare):
        # "X" in os.environ
        if len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn)) and _names_environ(node.comparators[0]):
            self._record(node.left, node.lineno, "env")
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef):
        if any(ast.unparse(b).endswith("BaseSettings") for b in node.bases):
            for st in node.body:
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.target.id != "model_config":
                    default = st.value
                    if isinstance(default, ast.Call) and _dotted(default.func).endswith("Field"):
                        kw = {k.arg: k.value for k in default.keywords if k.arg}
                        default = kw.get("default", default.args[0] if default.args else None)
                        alias = kw.get("validation_alias") or kw.get("alias")
                        for a in ast.walk(alias) if alias is not None else ():
                            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                                self.sink(a.value.upper(), f"{self.rel}:{st.lineno}", "settings", None, True)
                    self.sink(st.target.id.upper(), f"{self.rel}:{st.lineno}", "settings",
                              None if default is None else _lit(default), True)
        self.generic_visit(node)


def _lit(n: ast.AST) -> str:
    if isinstance(n, ast.Constant):
        return str(n.value)
    return ast.unparse(n)[:40]


def scan(root: str, component: str) -> Tuple[Dict[str, dict], List[str]]:
    """{name: {component, sites, how, defaults, import_time}} and the dynamic sites, for one source tree."""
    trees: Dict[str, ast.Module] = {}
    for p, rel in _files(root):
        try:
            with open(p, encoding="utf-8") as fh:
                trees[rel] = ast.parse(fh.read())
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
    helpers = _helpers(trees)
    names: Dict[str, dict] = defaultdict(lambda: {"component": component, "sites": [], "how": set(), "defaults": set(),
                                                   "import_time": False})
    dynamic: List[str] = []

    def sink(name, site, how, default, at_import):
        e = names[name]
        e["sites"].append(site)
        e["how"].add(how)
        if default is not None:
            e["defaults"].add(default)
        e["import_time"] = e["import_time"] or at_import

    for rel, tree in trees.items():
        _Scan(rel, _module_constants(tree), helpers, sink, dynamic, _aliases(tree), _module_tables(tree)).visit(tree)
    return dict(names), dynamic


# ── classification (the stack's flag map rules) and the backfill ──────────────────────────────────────────────────────
BOOL = {"true", "false", "0", "1", "on", "off", "yes", "no"}
MODE = {"off", "shadow", "enforce", "observe", "on", "master", "home", "member", "lock", "local", "fixed", "threshold"}
SECRET = re.compile(r"(SECRET|PASSWORD|PASSWD|_PASS$|_PASS_|TOKEN(_|$)|API_KEY|_KEY$|PRIVATE|CREDENTIAL|DSN|SIGNING)")
SWITCH_NAME = re.compile(r"(_ENABLED|_MODE|_ENFORCE|_REQUIRED|_ALLOWED|_ACTIVE|_ON|_OFF|_DISABLED)$")


def is_switch(name: str, defaults: Iterable[str]) -> bool:
    if SECRET.search(name):
        return False
    if SWITCH_NAME.search(name) or name.startswith(("IS_", "ENABLE_", "DISABLE_", "ALLOW_", "REQUIRE_", "FF_")):
        return True
    return any(str(d).strip("'\"").lower() in BOOL | MODE for d in defaults)


def code_names() -> Tuple[Dict[str, dict], List[str]]:
    """Both trees: the registry's always, the TEG's when its source is found (a name both read is the registry's entry
    with component "both")."""
    reg, dyn = scan(REGISTRY_SRC, "registry")
    t = teg_src()
    if t:
        teg, tdyn = scan(t, "teg")
        dyn += [f"teg:{d}" for d in tdyn]
        for n, e in teg.items():
            if n in reg:
                reg[n]["component"] = "both"
                reg[n]["sites"] += [f"teg:{s}" for s in e["sites"]]
                reg[n]["defaults"] |= e["defaults"]
            else:
                e["sites"] = [f"teg:{s}" for s in e["sites"]]
                reg[n] = e
    return reg, dyn


def norm_default(d: str) -> str:
    """A default as the manifest writes it: unquoted, a Python bool as the word its reader compares with."""
    s = str(d).strip("'\"")
    return {"True": "true", "False": "false"}.get(s, s)


def compare(names: Dict[str, dict], m: dict, teg_scanned: bool) -> Dict[str, List[str]]:
    """The drift both ways: names the code reads that the manifest does not declare, and names it declares that no code
    reads (a retired entry is declared on purpose; a TEG name counts only when the TEG's source was scanned)."""
    declared = {s["name"] for s in m["switches"] if not s["name"].startswith("db:")} | set(m["config"])
    quiet = {s["name"] for s in m["switches"] if s.get("retired")}
    if not teg_scanned:
        quiet |= {s["name"] for s in m["switches"] if s.get("component") == "teg"}
    return {"undeclared": sorted(set(names) - declared), "read_nowhere": sorted(declared - set(names) - quiet)}


def report(names: Dict[str, dict], dyn: List[str], drift: Dict[str, List[str]], teg_scanned: bool) -> str:
    lines = [f"{len(names)} names read ({sum(1 for e in names.values() if e['component'] != 'teg')} by the registry, "
             f"{sum(1 for e in names.values() if e['component'] in ('teg', 'both'))} by the TEG"
             f"{'' if teg_scanned else ': NOT SCANNED, its source was not found'}), {len(dyn)} dynamic sites"]
    lines.append(f"undeclared (read by the code, not in config/switches.json): {len(drift['undeclared'])}"
                 + (": " + " ".join(drift["undeclared"]) if drift["undeclared"] else ""))
    lines.append(f"read nowhere (declared, no code reads it): {len(drift['read_nowhere'])}"
                 + (": " + " ".join(drift["read_nowhere"]) if drift["read_nowhere"] else ""))
    if drift["undeclared"] or drift["read_nowhere"]:
        lines.append("fix: python3 scripts/switch_scan.py --backfill declares the new names; describe each switch by hand, "
                     "and take out an entry no code reads")
    return "\n".join(lines)


def _load_catalog():
    """services/env_catalog, loaded by its path (standard library only: it imports nothing from the package)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_switch_scan_env_catalog", CATALOG_FILE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                 # a dataclass looks its module up while it is created
    spec.loader.exec_module(mod)
    return mod


def derived_fields() -> Dict[str, dict]:
    """{name: fields} the manifest takes from the two lists that already name switches: the env catalog (catalog_key,
    scope) and config/operator_switches.json (profiles, retired)."""
    out: Dict[str, dict] = defaultdict(dict)
    ec = _load_catalog()
    for e in ec.CATALOG:
        for opt in e.options:
            for n in e.writes[opt]:
                out[n].setdefault("catalog_key", e.key)
                out[n].setdefault("scope", e.scope)
    for r in ec.RETIRED:
        out[r["env"]]["retired"] = True
    with open(OPERATOR_LIST, encoding="utf-8") as fh:
        ops = json.load(fh)
    for sw in ops.get("switches") or []:
        prof = out[sw["key"]].setdefault("profiles", {})
        for p in sw["profiles"]:
            prof[p] = sw["value"]
    for r in ops.get("retired") or []:
        out[r["key"]]["retired"] = True
    return dict(out)


def backfill(path: str = MANIFEST) -> Tuple[int, int, int]:
    """Declare every name the code reads and the manifest does not: a switch-like name (or one a list above names) as a
    switch entry marked `"backfilled": true` (what it needs to work is not known yet), any other as a config name; then
    fill each switch's catalog key, scope, profiles and retired mark from their lists. Every hand-written field stays as
    it is. Returns (switches added, config names added, entries whose derived fields changed)."""
    with open(path, encoding="utf-8") as fh:
        m = json.load(fh)
    declared = {s["name"] for s in m["switches"]} | set(m["config"])
    names, _ = code_names()
    derived = derived_fields()
    add_sw = add_cfg = changed = 0
    for n in sorted(names):
        if n in declared:
            continue
        e = names[n]
        if n in derived or is_switch(n, e["defaults"]):
            entry = {"name": n, "component": e["component"], "backfilled": True}
            ds = sorted({norm_default(d) for d in e["defaults"]})
            if len(ds) == 1:
                entry["default"] = ds[0]
            m["switches"].append(entry)
            add_sw += 1
        else:
            m["config"].append(n)
            add_cfg += 1
    for entry in m["switches"]:
        want = derived.get(entry["name"]) or {}
        for k, v in want.items():
            if entry.get(k) != v:
                entry[k] = v
                changed += 1
    m["switches"].sort(key=lambda s: s["name"])
    m["config"] = sorted(set(m["config"]))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(m, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    return add_sw, add_cfg, changed


def main(argv: List[str]) -> int:
    if "--backfill" in argv:
        sw, cfg, changed = backfill()
        print(f"backfilled {sw} switch(es) and {cfg} config name(s) into {MANIFEST}; {changed} derived field(s) updated")
        return 0
    names, dyn = code_names()
    teg_scanned = teg_src() is not None
    with open(MANIFEST, encoding="utf-8") as fh:
        m = json.load(fh)
    drift = compare(names, m, teg_scanned)
    print(report(names, dyn, drift, teg_scanned))
    return 1 if "--strict" in argv and (drift["undeclared"] or drift["read_nowhere"]) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
