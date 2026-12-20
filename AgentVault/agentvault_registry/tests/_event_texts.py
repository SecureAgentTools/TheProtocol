"""V0687 87-EV: the places where a text can get into an event, read from the registry's source.

`places(sources)` goes through every call that sends an event and answers the fields that may hold a text:

  * one that is typed at a door: a free text field of the request's body, or a free text parameter of the route;
  * one that is named like a text (`reason`, `note`, `title`, ...) or like the address a caller came from (`source_ip`), or is
    read from something named so;
  * `*`, data that is built where this reading does not reach.

A value is followed through the variables of its function, through loops, conditions and the methods of a text (`.strip()`),
and into a helper: a call of `_emit_x(db, why)` is judged by the field under which `_emit_x` sends its second parameter, and is
reported where the text comes from, not in the helper. A function that sends an event and is not called after it (`punish(db, why)`)
is judged by itself for what is named like a text, and at its callers for what a door types. A message to the webhooks of the one
person an act is about is no event and may tell them the words; one to every subscriber is judged like an event. What cannot be a
text is left out: constants, numbers, comparisons, times, the codes of services/act_words, and the words handed to
`act_words.keep`, because the audit log is where they belong.

Its limits: the answer of an awaited call (a database, a service) is judged by its names only; a function is found by its name,
so one that shares its name with another file's is followed only inside its own file; a request's field with one of the names in
CODE is taken for a code; and the events of the other services are not read (the ledger's: its tests/test_event_kind_v0687.py).

The registry posts an event by a function with `emit` in its name (only event_emitter.py speaks to the store), so the calls are
found by that. tests/test_event_words_v0687.py holds the list of the places that are meant to be there.
"""
from __future__ import annotations

import ast
import functools
import pathlib
import re
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

TEXT = re.compile(r"(?:^|_)(?:reasons?|notes?|comments?|messages?|descriptions?|title|subject|summary|text|details?|statement|"
                  r"explanation|justification|memo|words|feedback|remark|cause|errors?|email|content|body|ips?)$")
# a request's field of such a name is an id, a number, a time, a code, or a name that is public by itself
CODE = re.compile(r"(?:^|_)(?:(?<!reference_)(?<!external_)ids?|dids?|oid|sid|uuid|hash|digest|urls?|uri|domain|slug|currency|units?|"
                  r"amount|price|fee|at|until|on|seq|token|signature|key|nonce|status|state|mode|kind|type|role|roles|code|tier|ticker|"
                  r"side|format|hri|fingerprint|locale|country|jurisdiction|window|period|count|limit|score|value|rate|percent|bps|days|"
                  r"hours|seconds|severity|level|environment|scope|scopes|permissions|registry|names?|method|jwk)$")
# a call of these is never a text: a number, a yes or no, a time, one of the registry's codes, the id of an audit row
NO_TEXT = {"len", "bool", "int", "float", "Decimal", "isoformat", "code", "act_id", "keep", "keep_after"}
EMITTER = {"emit", "emit_background", "emit_or_report", "emit_event"}
DATA = ("data", "event_data", "payload", "extra")           # the parameters of these four that hold the event's data ...
NO_DATA = ("event_type", "aggregate_type", "db", "where")   # ... and those that say nothing of their own
ADDS = ("update", "setdefault", "append", "extend", "insert", "add")        # what puts something into a dict, a list or a set
ROUTE = ("post", "put", "patch", "delete", "get", "api_route")
Functions = (ast.FunctionDef, ast.AsyncFunctionDef)
Field = Tuple[Optional[str], str, str, ast.AST]             # (event, field, the name that says most about the value, value)


class Place(NamedTuple):
    file: str
    function: str
    event: str
    field: str

    def __str__(self) -> str:
        return f"{self.file} {self.function} {self.event}.{self.field}"


def _name(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def _to_one_person(call: ast.Call) -> bool:
    return _name(call) == "dispatch_webhook_for_agents" or (
        _name(call) == "dispatch_webhook_event" and any(k.arg == "developer_id" for k in call.keywords))


def _told(value: ast.AST) -> str:
    """The name a value is read under: `row.reason`, `d["reason"]`, `d.get("reason")`, `getattr(row, "reason", None)`."""
    if isinstance(value, ast.Attribute):
        return value.attr
    said = value.slice if isinstance(value, ast.Subscript) else next(
        (a for a in value.args if isinstance(a, ast.Constant)), None) if isinstance(value, ast.Call) and _name(value) in ("get", "getattr", "pop") else None
    return said.value if isinstance(said, ast.Constant) and isinstance(said.value, str) else ""


class _Package:
    """The functions and the request models of these files."""

    def __init__(self, sources: Dict[str, str]):
        self.functions: List[_Function] = []
        self.named: Dict[str, List[_Function]] = {}
        self.classes: Dict[str, List[Tuple[Dict[str, str], List[str]]]] = {}
        for file, source in sources.items():
            self._read(file, ast.parse(source), None)

    def _read(self, file: str, node: ast.AST, outer: Optional["_Function"]) -> None:
        for n in ast.iter_child_nodes(node):
            inner = outer
            if isinstance(n, Functions):
                inner = _Function(self, file, n, outer)
                self.functions.append(inner)
                self.named.setdefault(n.name, []).append(inner)
            elif isinstance(n, ast.ClassDef):
                fields = {s.target.id: ast.unparse(s.annotation) + (f" = {ast.unparse(s.value)}" if s.value is not None else "")
                          for s in n.body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)}
                self.classes.setdefault(n.name, []).append((fields, [ast.unparse(b).split(".")[-1] for b in n.bases]))
            self._read(file, n, inner)

    def helpers(self, name: str, file: str) -> List["_Function"]:
        found = self.named.get(name, [])
        return [f for f in found if f.file == file] or (found if "emit" in name.lower() or len(found) == 1 else [])

    @functools.lru_cache(maxsize=None)
    def is_body(self, name: str, depth: int = 0) -> bool:
        return depth < 8 and any("BaseModel" in bases or any(self.is_body(b, depth + 1) for b in bases if b != name)
                                 for _f, bases in self.classes.get(name, ()))

    @functools.lru_cache(maxsize=None)
    def declared(self, model: str, field: str, depth: int = 0) -> str:
        for fields, bases in self.classes.get(model, ()):
            if field in fields:
                return fields[field]
            for base in bases if depth < 8 else ():
                got = self.declared(base, field, depth + 1) if base != model else ""
                if got:
                    return got
        return ""

    def part(self, model: str, field: str) -> Optional[str]:
        """The request model a field holds, alone or in a list."""
        return next((n for n in re.findall(r"\w+", self.declared(model, field).split(" = ")[0]) if self.is_body(n)), None)

    def takes_text(self, model: str, field: str) -> bool:
        kind = self.declared(model, field)
        return (not CODE.search(field) and bool(re.search(r"\b(?:str|Any|[Dd]ict|[Ll]ist|constr)\b", kind))
                and not re.search(r"Literal|pattern=|regex=|Enum|UUID", kind))


class _Function:
    """One function: its parameters, what its lines put into each variable, and what it sends."""

    def __init__(self, package: _Package, file: str, node: ast.AST, outer: Optional["_Function"]):
        self.package, self.file, self.node, self.outer = package, file, node, outer
        a = node.args
        self.positional = [x.arg for x in a.posonlyargs + a.args if x.arg not in ("self", "cls")]
        self.rest, self.more = a.vararg and a.vararg.arg, a.kwarg and a.kwarg.arg
        self.params = {x.arg: ast.unparse(x.annotation) if x.annotation else "" for x in
                       a.posonlyargs + a.args + a.kwonlyargs + [v for v in (a.vararg, a.kwarg) if v]}
        self.helper = "emit" in node.name.lower()           # what it only hands on is judged where it is called

    @functools.cached_property
    def lines(self) -> List[ast.AST]:
        out, waiting = [], list(ast.iter_child_nodes(self.node))
        while waiting:                                      # a function inside is a function of its own
            n = waiting.pop()
            out.append(n)
            if not isinstance(n, Functions):
                waiting.extend(ast.iter_child_nodes(n))
        return out

    @functools.cached_property
    def bodies(self) -> Dict[str, str]:
        kinds = {p: re.sub(r"^Optional\[(.*)\]$", r"\1", k).split(".")[-1].strip("'\"") for p, k in self.params.items()}
        return {**(self.outer.bodies if self.outer else {}), **{p: k for p, k in kinds.items() if self.package.is_body(k)}}

    @functools.cached_property
    def typed(self) -> Set[str]:
        """A route's own parameters that take a free text, or a whole body without a model."""
        route = any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ROUTE for d in self.node.decorator_list)
        mine = {p for p, k in self.params.items() if route and re.search(r"\b(?:str|[Dd]ict)\b", k) and not CODE.search(p)}
        return mine | (self.outer.typed - set(self.params) if self.outer else set())

    @functools.cached_property
    def built(self) -> Dict[str, List[ast.AST]]:
        out = {k: list(v) for k, v in self.outer.built.items() if k not in self.params} if self.outer else {}

        def put(to: ast.AST, value: ast.AST) -> None:
            if isinstance(to, ast.Name):
                out.setdefault(to.id, []).append(value)
            elif isinstance(to, ast.Subscript):             # d["a"]["b"] = x is d = {"a": {"b": x}}
                put(to.value, ast.Dict(keys=[to.slice], values=[value]))
            elif isinstance(to, (ast.Tuple, ast.List)):
                each = value.elts if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(to.elts) else [value] * len(to.elts)
                for one, its in zip(to.elts, each):
                    put(one, its)
        for n in self.lines:
            if isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                put(n.target, n.iter)
            elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and n.value is not None:
                for to in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    put(to, n.value)
            elif isinstance(n, ast.Call) and _name(n) in ADDS and isinstance(n.func, ast.Attribute):
                if _name(n) == "setdefault":
                    put(n.func.value, ast.Dict(keys=n.args[:1], values=n.args[1:2]) if len(n.args) > 1 else ast.Dict(keys=[], values=[]))
                else:
                    for value in n.args + [ast.Dict(keys=[ast.Constant(k.arg)], values=[k.value]) if k.arg else k.value for k in n.keywords]:
                        put(n.func.value, value)
        return out

    def model(self, value: ast.AST, seen: Tuple[str, ...] = ()) -> Optional[str]:
        """The request model a value is: the body itself, one of its parts, or a variable set from one."""
        if isinstance(value, ast.Name):
            if value.id in self.bodies or value.id in seen:
                return self.bodies.get(value.id)
            return next(filter(None, (self.model(v, seen + (value.id,)) for v in self.built.get(value.id, ()))), None)
        if isinstance(value, ast.Attribute):
            owner = self.model(value.value, seen)
            return self.package.part(owner, value.attr) if owner else None
        if isinstance(value, ast.BoolOp):
            return next(filter(None, (self.model(v, seen) for v in value.values)), None)
        return self.model(value.value, seen) if isinstance(value, ast.Subscript) else None

    # -------------------------------------------------------------------------------------------------- what a call sends
    def fields(self, value: ast.AST, seen: Tuple[str, ...] = ()) -> List[Tuple[str, ast.AST]]:
        """The (field, value) pairs of an event's data; ("*", value) for what is built somewhere else."""
        if isinstance(value, ast.Constant):
            return []
        if isinstance(value, ast.Dict):
            return [f for k, v in zip(value.keys, value.values) for f in (
                self.fields(v, seen) if k is None else [(str(k.value) if isinstance(k, ast.Constant) else ast.unparse(k), v)])]
        if isinstance(value, ast.IfExp):
            return self.fields(value.body, seen) + self.fields(value.orelse, seen)
        if isinstance(value, ast.BoolOp):
            return [f for v in value.values for f in self.fields(v, seen)]
        if isinstance(value, ast.Call) and _name(value) == "dict":
            return ([f for a in value.args for f in self.fields(a, seen)]
                    + [f for k in value.keywords for f in ([(k.arg, k.value)] if k.arg else self.fields(k.value, seen))])
        if isinstance(value, ast.Name) and value.id not in seen and value.id in self.built:
            parameter = [("*", value)] if value.id in self.params else []
            return parameter + [f for v in self.built[value.id] for f in self.fields(v, seen + (value.id,))]
        return [("*", value)]

    def bound(self, call: ast.Call, caller: "_Function") -> Iterator[Tuple[str, ast.AST]]:
        """(parameter of this function, value) as a call hands them over."""
        for i, value in enumerate(call.args):
            if i < len(self.positional) or self.rest:
                yield (self.positional[i] if i < len(self.positional) else self.rest), value
        for k in call.keywords:
            for name, value in [(k.arg, k.value)] if k.arg else caller.fields(k.value):
                if name in self.params:
                    yield name, value
                elif self.more:
                    yield self.more, value if name == "*" else ast.Dict(keys=[ast.Constant(name)], values=[value])

    def sent(self, call: ast.Call) -> List[Field]:
        """What a call puts into an event. The event is None where neither the call nor the helper it calls names it."""
        kind = next((k.value for k in call.keywords if k.arg == "event_type"), None) or next(
            (a for a in call.args if isinstance(a, ast.Constant) and re.match(r"[A-Z]\w*[a-z]\w*$", str(a.value))), None)
        event = str(kind.value) if isinstance(kind, ast.Constant) else None
        helpers = [] if _name(call) in EMITTER else self.package.helpers(_name(call), self.file)
        if helpers:
            return [(its or event, *rest) for h in helpers for parameter, value in h.bound(call, self)
                    for its, field, name in sorted(h.hands_on.get(parameter, ()), key=str)
                    for rest in ([(f, f, v) for f, v in self.fields(value)] if field == "*" else [(field, name, value)])]
        data = [k.value for k in call.keywords if k.arg in DATA or k.arg is None] or [
            a for a in call.args if isinstance(a, ast.Dict)
            or (isinstance(a, ast.Name) and any(isinstance(v, ast.Dict) for v in self.built.get(a.id, ())))] or (
            call.args[2:3] if _name(call) in EMITTER else [])
        return ([(event, f, f, v) for d in data for f, v in self.fields(d)]
                + [(event, k.arg, k.arg, k.value) for k in call.keywords if k.arg and k.arg not in DATA + NO_DATA])

    @functools.cached_property
    def calls(self) -> List[ast.Call]:
        return [n for n in self.lines if isinstance(n, ast.Call) and "emit" in _name(n).lower()]

    @functools.cached_property
    def others(self) -> List[ast.Call]:
        """The calls of a function that sends an event and is not named after it."""
        return [n for n in self.lines if isinstance(n, ast.Call) and "emit" not in _name(n).lower() and not _to_one_person(n)
                and any(h.hands_on for h in self.package.helpers(_name(n), self.file))]

    @functools.cached_property
    def hands_on(self) -> Dict[str, Set[Tuple[Optional[str], str, str]]]:
        """{parameter: the (event, field, name) triples it ends up in}."""
        self.__dict__["hands_on"] = out = {}                # a function that calls itself
        for call in self.calls + self.others:
            for event, field, name, value in self.sent(call):
                for leaf in self.leaves(value):
                    if isinstance(leaf, ast.Name) and leaf.id in self.params and (field != "*" or leaf is value or leaf.id in DATA):
                        said = leaf.id if TEXT.search(leaf.id) and not TEXT.search(name) else name
                        out.setdefault(leaf.id, set()).add((event, field, said))
        return out

    # ------------------------------------------------------------------------------------------------ what may be a text
    def leaves(self, value: ast.AST, seen: Tuple[str, ...] = ()) -> Iterator[ast.AST]:
        """Where a value comes from: parameters, columns, answers. Nothing for what cannot be a text."""
        if isinstance(value, (ast.Constant, ast.Compare, ast.UnaryOp, ast.Lambda)) or (isinstance(value, ast.Call) and _name(value) in NO_TEXT):
            return
        inside: List[ast.AST] = []
        if isinstance(value, ast.Name):
            if value.id in self.params or value.id not in self.built:
                yield value
            inside = self.built.get(value.id, []) if value.id not in seen else []
            seen += (value.id,)
        elif isinstance(value, (ast.Attribute, ast.Await)) or _told(value):
            yield value
        elif isinstance(value, ast.Call):
            yield value
            inside = ([value.func.value] if isinstance(value.func, ast.Attribute) else []) + value.args + [k.value for k in value.keywords]
        elif isinstance(value, ast.IfExp):
            inside = [value.body, value.orelse]
        elif isinstance(value, ast.Subscript):
            inside = [value.value]
        else:
            inside = [v for v in ast.iter_child_nodes(value) if isinstance(v, (ast.expr, ast.comprehension))]
        for v in inside:
            yield from self.leaves(v.iter if isinstance(v, ast.comprehension) else v, seen)

    def is_text(self, name: str, leaf: ast.AST) -> bool:
        if isinstance(leaf, ast.Name) and self.helper and leaf.id in self.params and leaf.id not in self.bodies:
            return False                                    # judged where the helper is called
        if name == "*" or TEXT.search(name) or self.is_typed(leaf):
            return True
        if isinstance(leaf, ast.Attribute) and self.model(leaf.value):
            return False                                    # a field of the request that takes no text
        return bool(TEXT.search(leaf.id if isinstance(leaf, ast.Name) else _told(leaf)))

    def is_typed(self, leaf: ast.AST) -> bool:
        """Whether a door takes this as a free text: a parameter of the route, a field of its body, a key of a body without a model."""
        if self.free(leaf):
            return True
        told = _told(leaf)
        if told and not isinstance(leaf, ast.Attribute) and not CODE.search(told):     # a key of a body that has no model
            on = leaf.value if isinstance(leaf, ast.Subscript) else leaf.func.value if isinstance(leaf.func, ast.Attribute) else None
            return on is not None and any(self.free(v) for v in self.leaves(on))
        return False

    def free(self, leaf: ast.AST) -> bool:
        """A part of the request itself that takes anything."""
        model = self.model(leaf.value) if isinstance(leaf, ast.Attribute) else None
        return (isinstance(leaf, ast.Name) and leaf.id in self.typed) or bool(model and self.package.takes_text(model, leaf.attr))


def places(sources: Dict[str, str]) -> List[Place]:
    """The places in these files ({name: source}), each once."""
    found: Dict[Place, Any] = {}
    for fn in _Package(sources).functions:
        for calls, text in ((fn.calls, fn.is_text), (fn.others, lambda _name, leaf: fn.is_typed(leaf))):
            for call in calls:
                for event, field, name, value in fn.sent(call):
                    if field != "audit_id" and any(text(name, leaf) for leaf in fn.leaves(value)):
                        found[Place(fn.file, fn.node.name, event or _name(call), field)] = None
    return list(found)


def package() -> Dict[str, str]:
    """The registry's own source, without its console's files and the API tester's contracts."""
    import agentvault_registry
    src = pathlib.Path(agentvault_registry.__file__).parent
    return {p.relative_to(src).as_posix(): p.read_text(encoding="utf-8") for p in sorted(src.rglob("*.py"))
            if not {"static", "api_tests"} & set(p.relative_to(src).parts)}
