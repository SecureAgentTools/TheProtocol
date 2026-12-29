"""V0690 90-MW (helper, not a test file): the effect survey's rules, apart from its process.

mcp_effect_row_survey.py runs them on the whole registry in a process of its own; tests/test_mcp_effect_row_survey_90mw.py runs them on
a small contracts tree of its own, so each rule is seen to find what it must. Nothing here touches httpx.
"""
from __future__ import annotations

import ast
from typing import Optional
from pathlib import Path

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
GROUPS = ("effect", "database", "counted", "reason", "success answer only", "refusal only", "stated not measured", "never called",
          "generic contract only")
WITHOUT = frozenset(GROUPS[4:])
DECLARED = ("database", "counted", "reason")
# A row looks at a tool's effect when the tool's row is judged against something read afterwards. The helpers by what they do:
EFFECT_HELPERS = {"_read_back", "_detail_shows", "_admission_read_back"}      # read a door afterwards and judge the tool's row
JUDGE_HELPERS = {"_bug", "_bugfind", "_check", "_chat_bug", "_fault", "fault"}  # judge the tool's row (against what came before)
CALL_HELPERS = {"_exec_step", "step", "call", "rpc", "_call", "rpc_admin", "_admin", "tool", "act", "reach", "asked", "_under", "_ask",
                "_field",
                "effect", "_admin_effect", "_made_by"}                        # these three record the answer, its check, nothing read
DB_READ_HELPERS = {"_read", "db", "db_json", "_target_db", "read_rows"}       # the target's database, read
UNMEASURED_HELPERS = {"effect_unmeasured", "unmeasured", "_not_measured", "_nm"}
REFUSAL_HELPERS = {"refusal_step", "refusal_row", "_expect_refusal"}
NOT_READ = {"mcp_contracts.py", "effect_rows.py", "__init__.py"}


def bare(n: str) -> str:
    return n[len("theprotocol_"):] if n.startswith("theprotocol_") else n


NAME_WRAPPERS = {"_tool_named", "tool_of", "tool_named", "effect_name", "admin_effect_row"}
PRIORITY = ("effect", "judge", "refusal", "unmeasured", "called")


def find_wrappers(trees) -> set:
    """The tester's own name wrappers: a function of one parameter that returns it joined to "theprotocol_" (_t, _tool_named,
    tool_of)."""
    found = set()
    for tree in trees:
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or len(fn.args.args) != 1:
                continue
            body = [b for b in fn.body if not (isinstance(b, ast.Expr) and isinstance(getattr(b, "value", None), ast.Constant))]
            if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
                continue
            ret = body[0].value
            param = fn.args.args[0].arg
            uses = any(isinstance(x, ast.Name) and x.id == param for x in ast.walk(ret))
            prefix = any(isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.startswith("theprotocol_")
                         for x in ast.walk(ret)) or any(isinstance(x, ast.Name) and x.id == "PREFIX" for x in ast.walk(ret))
            if uses and prefix:
                found.add(fn.name)
    return found


def _fname(call: ast.Call) -> str:
    return getattr(call.func, "attr", "") or getattr(call.func, "id", "")


def _params(fn) -> set:
    a = fn.args
    return {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs} | ({a.vararg.arg} if a.vararg else set()) | ({a.kwarg.arg} if a.kwarg else set())


class _Scopes(ast.NodeVisitor):
    """Each call of a module with its innermost function, and the string bindings of every scope by line (a name may be bound
    to several strings: a loop over a tuple, a reused local)."""

    def __init__(self):
        self.calls = []                 # (call, function node or None)
        self.funcs = []                 # every function and method
        self.calls_in = {}              # function -> the calls inside it (nested functions' too)
        self.binds = {}                 # scope node or None -> name -> [(line, value node)]
        self.stack = [None]

    def _bind(self, target, value, line):
        scope = self.binds.setdefault(self.stack[-1], {})
        if isinstance(target, ast.Name):
            scope.setdefault(target.id, []).append((line, value))
        elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts):
            for t, v in zip(target.elts, value.elts):
                self._bind(t, v, line)

    def visit_FunctionDef(self, node):
        self.funcs.append(node)
        self.stack.append(node)
        self.generic_visit(node)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assign(self, node):
        for t in node.targets:
            self._bind(t, node.value, node.lineno)
        self.generic_visit(node)

    def visit_For(self, node):
        if isinstance(node.target, ast.Name):
            self._bind(node.target, node.iter, node.lineno)
        elif isinstance(node.target, ast.Tuple) and isinstance(node.iter, (ast.Tuple, ast.List)):
            rows = [r for r in node.iter.elts if isinstance(r, (ast.Tuple, ast.List)) and len(r.elts) == len(node.target.elts)]
            for i, t in enumerate(node.target.elts):
                if isinstance(t, ast.Name) and rows:
                    self._bind(t, ast.Tuple(elts=[r.elts[i] for r in rows], ctx=ast.Load()), node.lineno)
        self.generic_visit(node)

    visit_AsyncFor = visit_For

    def visit_Call(self, node):
        self.calls.append((node, self.stack[-1]))
        for f in self.stack[1:]:
            self.calls_in.setdefault(f, []).append(node)
        self.generic_visit(node)


def _strings(node, scopes: _Scopes, scope, line: int, depth: int = 0) -> set:
    """The strings a node may stand for: a literal, a name bound before the line in its function (else in the module), a
    wrapper of one (_tool_named("x")), or the members of a tuple or list."""
    if depth > 4 or node is None:
        return set()
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return set().union(*(_strings(e, scopes, scope, line, depth + 1) for e in node.elts)) if node.elts else set()
    if isinstance(node, ast.Call) and _fname(node) in NAME_WRAPPERS and node.args:
        return _strings(node.args[0], scopes, scope, line, depth + 1)
    if isinstance(node, ast.Name):
        if scope is not None:
            found = [(ln, v) for ln, v in scopes.binds.get(scope, {}).get(node.id, []) if ln <= line]
            if found:
                latest = max(ln for ln, _v in found)
                return set().union(*(_strings(v, scopes, scope, ln, depth + 1) for ln, v in found if ln == latest))
            if node.id in _params(scope):
                return set()            # a parameter: what it holds is the caller's
        found = scopes.binds.get(None, {}).get(node.id, [])
        if found:
            return _strings(found[-1][1], scopes, None, 10 ** 9, depth + 1)
    return set()


def _own_params(fn) -> list:
    """The positional parameters a caller fills, without a method's self or cls."""
    names = [x.arg for x in fn.args.posonlyargs + fn.args.args]
    return names[1:] if names and names[0] in ("self", "cls") else names


def _base() -> dict:
    return {**{n: "called" for n in CALL_HELPERS}, **{n: "unmeasured" for n in UNMEASURED_HELPERS},
            **{n: "refusal" for n in REFUSAL_HELPERS}, **{n: "judge" for n in JUDGE_HELPERS},
            **{n: "effect" for n in EFFECT_HELPERS}}


class _Reader:
    """Resolves which tools a call names, and which calls of a function read something."""

    def __init__(self, names: set, readers: set):
        self.names, self.readers = names, readers
        self.known = {bare(n): n for n in names}
        self.read_funcs: set = set()

    def find_read_funcs(self, modules: list, helpers: Optional[dict] = None) -> None:
        """The tester's own functions that read: one that reads the database or calls a tool that only reads, or calls such a
        function (_balance, _status). `helpers` adds the call helpers of the tester's own (_admin_read)."""
        called = {n for n, k in _base().items() if k == "called"} | {n for n, (k, _p) in (helpers or {}).items() if k == "called"}
        for _round in range(8):
            grown = False
            for scopes, _p in modules:
                for fn in scopes.funcs:
                    if fn.name in self.read_funcs:
                        continue
                    for call in scopes.calls_in.get(fn, ()):
                        f = _fname(call)
                        if f in DB_READ_HELPERS or f in self.read_funcs or (
                                f in called and self.named(call, scopes, fn) & self.readers):
                            self.read_funcs.add(fn.name)
                            grown = True
                            break
            if not grown:
                break

    def tools(self, strings) -> set:
        res = set()
        for v in strings:
            v = v.replace("admin_effect: ", "")
            t = v if v in self.names else self.known.get(v)
            if t:
                res.add(t)
        return res

    def named(self, call, scopes, fn, places=None) -> set:
        idx = range(len(call.args)) if places is None else places
        out = set()
        for i in idx:
            if i < len(call.args):
                out |= self.tools(_strings(call.args[i], scopes, fn, call.lineno))
        return out

    def _is_read(self, call, scopes, fn, helpers) -> bool:
        f = _fname(call)
        if f in DB_READ_HELPERS or f in self.read_funcs:
            return True
        return helpers.get(f, ("",))[0] == "called" and bool(self.named(call, scopes, fn) & self.readers)

    def read_after_call(self, scopes, fn, line: int, helpers: dict, tool: str = "", param: str = "") -> bool:
        """Whether a judgement at `line` stands on a read: a read after the tool's last call before `line` in the function (call,
        read, judge), or, where the function does not call it, any read before `line`."""
        if fn is None:
            return False
        inside = scopes.calls_in.get(fn, ())
        last = 0
        for call in inside:
            if call.lineno >= line or call.lineno < last:
                continue
            kind, places = helpers.get(_fname(call), ("", set()))
            if kind != "called":
                continue
            if tool and tool in self.named(call, scopes, fn):
                last = call.lineno
            elif param and any(i < len(call.args) and isinstance(call.args[i], ast.Name) and call.args[i].id == param
                               for i in (places or range(len(call.args)))):
                last = call.lineno
        return any(last < call.lineno <= line and self._is_read(call, scopes, fn, helpers) for call in inside)   # <=: a read
        # inside the judgement's own arguments (moved(TOOL, before, await staked(), ...)) stands before it


def derive_helpers(modules: list, reader: "_Reader") -> dict:
    """helper name -> (kind, the argument positions that carry the tool's name).

    The base helpers carry it wherever their calls in the tester name a tool. A function of the tester's own is a helper of a
    kind when it hands one of its own parameters to a helper of that kind at the place that helper takes the tool; a function
    that judges its parameter's row after reading something is an effect helper. The strongest kind wins (PRIORITY)."""
    base = _base()
    helpers = {n: (k, set()) for n, k in base.items()}
    for scopes, _path in modules:
        for call, fn in scopes.calls:
            f = _fname(call)
            if f in base:
                for i, arg in enumerate(call.args):
                    if reader.tools(_strings(arg, scopes, fn, call.lineno)):
                        helpers[f][1].add(i)
    defs = [(scopes, fn) for scopes, _p in modules for fn in scopes.funcs if fn.name not in base]
    for _round in range(8):
        grown = False
        for scopes, fn in defs:
            params = _own_params(fn)
            reached = {}
            for call in scopes.calls_in.get(fn, ()):
                h = helpers.get(_fname(call))
                if not h:
                    continue
                kind, places = h
                for i in places:
                    if i < len(call.args) and isinstance(call.args[i], ast.Name) and call.args[i].id in params:
                        k = kind
                        if k == "judge" and reader.read_after_call(scopes, fn, call.lineno, helpers, param=call.args[i].id):
                            k = "effect"
                        reached.setdefault(k, set()).add(params.index(call.args[i].id))
            best = next((k for k in PRIORITY if k in reached), None)
            if best is None:
                continue
            old = helpers.get(fn.name)
            if old is None or PRIORITY.index(best) < PRIORITY.index(old[0]) or (old[0] == best and not reached[best] <= old[1]):
                helpers[fn.name] = (best, reached[best] | (old[1] if old and old[0] == best else set()))
                grown = True
        if not grown:
            break
    return helpers


def lifecycle_calls(names: set, root: Path, readers: set = frozenset()) -> dict:
    """tool -> {"effect"|"judged"|"called"|"refusal"|"unmeasured": [file:line]} from every contracts module but the declared
    tables. `readers` are the tools that only read (their annotation): a call of one is a read."""
    out: dict = {}
    modules, trees = [], []
    for path in sorted(root.glob("*.py")):
        if path.name in NOT_READ:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        trees.append(tree)
        scopes = _Scopes()
        scopes.visit(tree)
        modules.append((scopes, path))
    NAME_WRAPPERS.update(find_wrappers(trees))
    reader = _Reader(names, set(readers))
    reader.find_read_funcs(modules)
    helpers = derive_helpers(modules, reader)
    reader.find_read_funcs(modules, helpers)        # again with the tester's own call helpers, then the kinds again
    helpers = derive_helpers(modules, reader)
    base = _base()

    def note(tool, kind, where):
        out.setdefault(tool, {"effect": [], "judged": [], "called": [], "refusal": [], "unmeasured": []})[kind].append(where)

    for scopes, path in modules:
        for node, fn in scopes.calls:
            where = f"{path.name}:{node.lineno}"
            for kw in node.keywords:
                if kw.arg == "verify_against":
                    for t in reader.tools(_strings(kw.value, scopes, fn, node.lineno)):
                        note(t, "effect", where)
            fname = _fname(node)
            kind, places = helpers.get(fname, (None, set()))
            if kind is None and "refus" in fname.lower():
                kind, places = "refusal", None
            if kind is None:
                continue
            tools = reader.named(node, scopes, fn, None if fname in base or places is None else places)
            if not tools:
                continue
            events = any(kw.arg == "expect_events" and not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
                         for kw in node.keywords)
            if kind == "called" and events:
                kind = "effect"
            for t in tools:
                k = kind
                if k == "judge":
                    k = "effect" if reader.read_after_call(scopes, fn, node.lineno, helpers, tool=t) else "judged"
                note(t, k, where)
    return out


def group_of(contract: str, lc: dict, declared: str, stated: bool) -> str:
    """The first group that fits; `declared` is "database", "counted", "reason" or "" (effect_rows and the batches' tables)."""
    if contract == "effect" or lc["effect"]:
        return "effect"
    if declared in DECLARED:
        return declared
    lc = {**lc, "called": list(lc.get("called", [])) + list(lc.get("judged", []))}
    if lc["called"]:
        return "success answer only"
    if contract == "refusal" or lc["refusal"]:
        return "refusal only"
    if stated:
        return "stated not measured"
    return "never called" if contract == "skip" else "generic contract only"
