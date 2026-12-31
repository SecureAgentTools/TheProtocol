"""V0690 90-MZ: of every MCP tool that writes, who may, and whether a row of the tester asks as somebody who may not.

api_tests/contracts/who_may_rows.py says for each writer of the public server who the right one is (RIGHT) or why nobody can
ask without the right (NOT_JUDGED); every tool of the administrators' server has one right one, an administrator. ROWS names
the row in which somebody without the right asks, is refused for that reason, and the thing reads as before. The writers are the
effect survey's (tests/mcp_effect_row_survey.py, 90-MW, in a process of its own). An offline test holds every tool of the
administrators' server (ADMIN_HELD, point 2) and the public tools of OFFLINE. The writers that may be asked by somebody without
the right and have no such row and no offline test are held both ways to tests/mcp_who_may_census.json: a new one is red and named, and one
that got its row is red until it is taken off in the same commit. The list can only get shorter.
RED on the code before: none of this existed; nobody had counted which writers have such a row.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mcp_effect_row_rules as R  # noqa: E402

from agentvault_registry.api_tests.contracts import who_may_rows as WM  # noqa: E402

CENSUS = HERE / "mcp_who_may_census.json"
API_TESTS = Path(WM.__file__).resolve().parents[1]
ROW_DIRS = (API_TESTS / "contracts", API_TESTS / "federation_suite" / "tests")


# ---- a row names a function that exists and calls the tool

def _function(tree: ast.AST, name: str):
    return next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name), None)


def _keys(node) -> set:
    return {k.value for k in getattr(node, "keys", []) if isinstance(k, ast.Constant) and isinstance(k.value, str)}


def bound_in_a_table(tree: ast.AST, fn_name: str, bare: str) -> bool:
    """The module's table of flows binds the tool's name to the function: {"tool": fn} or {"tool": fn(...)}, or a
    comprehension {name: fn(x) for name, x in TABLE.items()} over a module dict whose keys hold the tool's name."""
    tables = {t.id: n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) or isinstance(n, ast.AnnAssign)
              for t in ([n.target] if isinstance(n, ast.AnnAssign) else n.targets)
              if isinstance(t, ast.Name) and isinstance(getattr(n, "value", None), ast.Dict)}

    def is_fn(v) -> bool:
        return (isinstance(v, ast.Name) and v.id == fn_name) or (isinstance(v, ast.Call) and R._fname(v) == fn_name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            if any(isinstance(k, ast.Constant) and k.value == bare and is_fn(v) for k, v in zip(node.keys, node.values)):
                return True
        if isinstance(node, ast.DictComp) and is_fn(node.value):
            for gen in node.generators:
                it = gen.iter
                src = it.func.value if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) else it
                if isinstance(src, ast.Name) and bare in _keys(tables.get(src.id)):
                    return True
    return False


def row_problem(where: str, tool: str, dirs=ROW_DIRS) -> str:
    """'' when `where` ("file.py: function: ...") names a function of the tester that exists and names `tool` in a call (by its
    name, a constant bound to it, or a wrapper of it), or is called in its module with the tool as an argument; else what is
    wrong."""
    parts = [p.strip() for p in where.split(":")]
    if len(parts) < 3 or not parts[0].endswith(".py") or not parts[1].isidentifier() or len(parts[2].split()) < 4:
        return f"{tool}: write 'file.py: function: who asks; what is read afterwards', not {where!r}"
    path = next((d / parts[0] for d in dirs if (d / parts[0]).is_file()), None)
    if path is None:
        return f"{tool}: no file {parts[0]} among the tester's rows"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fn = _function(tree, parts[1])
    if fn is None:
        return f"{tool}: {parts[0]} has no function {parts[1]}"
    scopes = R._Scopes()
    scopes.visit(tree)
    R.NAME_WRAPPERS.update(R.find_wrappers([tree]))
    full = tool if tool.startswith("theprotocol_") else "theprotocol_" + tool
    reader = R._Reader({full}, set())
    for call in scopes.calls_in.get(fn, ()):
        if reader.named(call, scopes, fn) or any(
                isinstance(k.value, ast.Constant) and k.value.value in (full, R.bare(full)) for k in call.keywords):
            return ""
    if any(isinstance(n, ast.Constant) and n.value in (full, R.bare(full)) for n in ast.walk(fn)):
        return ""
    if any(R._fname(call) == fn.name and reader.named(call, scopes, where_fn) for call, where_fn in scopes.calls):
        return ""                       # the tool is the function's parameter, and a caller in its module hands it over
    if bound_in_a_table(tree, fn.name, R.bare(full)):
        return ""                       # the module's table of flows runs the function as the tool's row
    return f"{tool}: {parts[0]}:{parts[1]} never names the tool"


TREE = '''
CANCEL = _t("toolCancel")


def _t(name):
    return "theprotocol_" + name


async def _order(run, stranger):
    verdict, _a, code = await run.asked("toolAsked", {"agent_jwt": stranger})
    run.must_refuse(CANCEL, verdict, code, "another agent cancelled it", "whether only its owner may")


async def _other(run):
    await run.asked("toolElse", {})


async def _either(run, tool):
    await run.asked(tool, {})


async def lifecycle(run):
    await _either(run, "theprotocol_toolHanded")


async def _flow(env, row):
    await env.call("theprotocol_toolSetup", {})       # makes what the row's own tool acts on: no row of toolSetup


def _maker(make):
    async def flow(env, row):
        pass
    return flow


MAKES = {"toolMade": 1, "toolMadeToo": 2}
FLOWS = {**{name: _maker(make) for name, make in MAKES.items()}, "toolFlowed": _flow}
'''


def test_a_row_must_name_a_function_that_names_the_tool(tmp_path):
    (tmp_path / "rows.py").write_text(TREE)
    d = (tmp_path,)
    assert row_problem("rows.py: _order: another agent asks; the owner's list reads it open", "toolAsked", d) == ""
    assert row_problem("rows.py: _order: another agent asks; the owner's list reads it open", "toolCancel", d) == ""
    assert "never names" in row_problem("rows.py: _other: another agent asks; the owner's list reads it", "toolAsked", d)
    assert row_problem("rows.py: _either: another agent asks; the owner's list reads it", "toolHanded", d) == ""
    assert row_problem("rows.py: _flow: another agent asks; the owner's list reads it", "toolFlowed", d) == ""
    assert row_problem("rows.py: _maker: another agent asks; the owner's list reads it", "toolMadeToo", d) == ""
    assert "never names" in row_problem("rows.py: _maker: another agent asks; the owner's list reads it", "toolFlowed", d)
    assert "never names" in row_problem("rows.py: _either: another agent asks; the owner's list reads it", "toolAsked", d)
    assert "no function" in row_problem("rows.py: _gone: another agent asks; the owner's list reads it", "toolAsked", d)
    assert "no file" in row_problem("nowhere.py: _order: another agent asks; the owner's list reads it", "toolAsked", d)
    assert "write 'file.py" in row_problem("rows.py: _order", "toolAsked", d)


# ---- a row holds its refusal to a named set of statuses (90-MZ: the walk by hand, made a test)

WHO_SETS = frozenset({"MAY_NOT", "MAY_NOT_OR_HIDDEN", "NOT_THE_SIGNER", "NOT_THE_INVITEE",      # earned_ad_writes_own
                      "OWN_SUBMISSION", "NOT_IN_THE_ROOM"})


def _names_a_set(fn) -> bool:
    return any((isinstance(n, ast.Name) and n.id in WHO_SETS) or (isinstance(n, ast.Attribute) and n.attr in WHO_SETS)
               for n in ast.walk(fn))


def who_set_problem(where: str, tool: str, dirs=ROW_DIRS) -> str:
    """'' when the function `where` names, or a function of its module it calls by name, or the tool's own entry in a table of
    the module (a maker's MAKES["tool"]), or the flow the row names ("in the flow NAME", where a door's wrapper is only asked),
    holds the refusal to one of WHO_SETS: a refusal of any status says nothing about who asked. Else what is wrong."""
    parts = [p.strip() for p in where.split(":")]
    path = next((d / parts[0] for d in dirs if (d / parts[0]).is_file()), None) if len(parts) > 2 else None
    if path is None:
        return f"{tool}: no file named in {where!r}"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fn = _function(tree, parts[1])
    if fn is None:
        return f"{tool}: {parts[0]} has no function {parts[1]}"
    if _names_a_set(fn):
        return ""
    module = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    called = {n.func.id for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    if any(_names_a_set(module[c]) for c in called if c in module and c != fn.name):
        return ""
    flow = re.search(r"\bin the flow (\w+)", where)
    if flow and _function(tree, flow.group(1)) is not None and _names_a_set(_function(tree, flow.group(1))):
        return ""
    bare = tool.removeprefix("theprotocol_")
    if any(isinstance(k, ast.Constant) and k.value == bare and _names_a_set(v)
           for d in ast.walk(tree) if isinstance(d, ast.Dict) for k, v in zip(d.keys, d.values)):
        return ""
    return f"{tool}: {parts[0]}:{parts[1]} holds the refusal to no named set ({', '.join(sorted(WHO_SETS))})"


SETS_TREE = '''
MAY_NOT = frozenset({401, 403})


async def _held(run):
    run.must_refuse("t", "refused", "403", "done", "what", MAY_NOT)


async def _helper(run):
    return MAY_NOT


async def _through_a_helper(run):
    await _helper(run)


async def _any_status(run):
    run.must_refuse("t", "refused", "409", "done", "what")


def _maker(make):
    async def flow(env):
        await hold(env, Case(may_not=MAY_NOT))
    return flow


def _table_maker(make):
    async def flow(env):
        await hold(env, Case(may_not=make.may_not))
    return flow


TABLE = {"toolHeld": Make(may_not=MAY_NOT), "toolLoose": Make()}


async def _door_wrapper(rig, door):
    return await call("toolDoor", door)


async def flow_that_judges(rig):
    st = await _door_wrapper(rig, "edit")
    return st in MAY_NOT


async def flow_that_takes_any(rig):
    st = await _door_wrapper(rig, "edit")
    return st >= 400
'''


def test_a_row_without_a_named_set_is_named(tmp_path):
    (tmp_path / "rows.py").write_text(SETS_TREE)
    d = (tmp_path,)
    assert who_set_problem("rows.py: _held: x", "toolA", d) == ""
    assert who_set_problem("rows.py: _through_a_helper: x", "toolA", d) == ""
    assert who_set_problem("rows.py: _maker: x", "toolA", d) == ""
    assert who_set_problem("rows.py: _table_maker: x", "toolHeld", d) == ""
    assert "holds the refusal to no named set" in who_set_problem("rows.py: _table_maker: x", "toolLoose", d)
    assert "holds the refusal to no named set" in who_set_problem("rows.py: _any_status: x", "toolA", d)
    assert "no function" in who_set_problem("rows.py: _gone: x", "toolA", d)
    assert who_set_problem("rows.py: _door_wrapper: in the flow flow_that_judges, a member edits", "toolDoor", d) == ""
    assert "holds the refusal to no named set" in who_set_problem(
        "rows.py: _door_wrapper: in the flow flow_that_takes_any, a member edits", "toolDoor", d)
    assert "holds the refusal to no named set" in who_set_problem(
        "rows.py: _door_wrapper: in the flow no_such_flow, a member edits", "toolDoor", d)


def test_the_who_rule_is_written_once():
    """90-MZ: "refused, but not for who asked" is one function (earned_ad_writes_own.not_for_who) that every row calls, so
    that nobody changes one copy and forgets the others."""
    found = sorted((p.relative_to(API_TESTS).as_posix(), p.read_text(encoding="utf-8").count("but not for who asked (HTTP"))
                   for p in API_TESTS.rglob("*.py") if "but not for who asked (HTTP" in p.read_text(encoding="utf-8"))
    assert found == [("contracts/earned_ad_writes_own.py", 1)], found


def test_every_row_holds_its_refusal_to_a_named_set():
    problems = [p for p in (who_set_problem(where, name) for name, where in WM.ROWS.items()) if p]
    assert not problems, f"{len(problems)} row(s) take a refusal of any status:\n" + "\n".join(problems)


# ---- a tool that answers 200 and gives the other one nothing is not judged only where a named row or test holds that

_HOLDER_TEST = re.compile(r"\btests/([A-Za-z0-9_]+\.py)\b")
_HOLDER_ROW = re.compile(r"\b([a-z][a-z0-9_]*)\.(_?[a-z][A-Za-z0-9_]*)\b")
_HELD = re.compile(r"\bholds (that|it)\b")


def missing_test_files(text: str) -> list:
    """91-MT: every tests/<file>.py a text names exists (a NOT_JUDGED reason's holder, or the holder a row of ROWS names for
    the case it does not ask live)."""
    return [f"no file tests/{name}" for name in _HOLDER_TEST.findall(text) if not (HERE / name).is_file()]


def holder_problems(reason: str) -> list:
    """What a NOT_JUDGED reason names as its holder and does not exist: tests/<file>.py, or <module>.<function> of a module
    among the rows (other dotted words, such as a route's file name, are not holders). A reason that says "holds that" or
    "holds it" names at least one holder that exists ("its agent holds the permission" is another sense)."""
    problems = missing_test_files(reason)
    found = len(_HOLDER_TEST.findall(reason)) - len(problems)
    for module, fn in _HOLDER_ROW.findall(reason):
        path = next((d / f"{module}.py" for d in ROW_DIRS if (d / f"{module}.py").is_file()), None)
        if path is None:
            continue
        if _function(ast.parse(path.read_text(encoding="utf-8")), fn) is None:
            problems.append(f"no function {fn} in {module}")
        else:
            found += 1
    if _HELD.search(reason) and not found:
        problems.append("says it is held, and names no holder that exists")
    return problems


def test_a_reason_held_elsewhere_names_a_holder_that_exists():
    bad = {tool: p for tool, reason in WM.NOT_JUDGED.items() if (p := holder_problems(reason))}
    bad.update({f"ROWS {tool}": p for tool, text in WM.ROWS.items() if (p := missing_test_files(text))})
    assert not bad, bad


@pytest.mark.parametrize("text,ok", [
    ("earned_refusal_slice2.py: _other_acts: ...; an organization's run: tests/test_org_workflows_v0677.py", True),
    ("earned_refusal_slice2.py: _other_acts: ...; an organization's run: tests/test_org_workflows_v0676.py", False),
])
def test_a_row_names_only_test_files_that_exist(text, ok):
    assert (missing_test_files(text) == []) is ok, missing_test_files(text)


@pytest.mark.parametrize("reason,ok", [
    ("answers 200; earned_ad_compared_private._exports holds that nobody else is given one", True),
    ("answers 200; earned_ad_compared_private._exportz holds that nobody else is given one", False),
    ("the record is the caller's own; tests/test_achievement_payout_owner.py holds it", True),
    ("the record is the caller's own; tests/test_no_such_file_90mz.py holds it", False),
    ("answers 200, and something somewhere holds that nothing is given", False),
    ("asks for a held flare before the owner (routers/fiat_onramp.py)", True),
    ("the caller's own; whether its agent holds the permission is the second question", True),
])
def test_the_holder_check_tells_a_named_holder_from_a_missing_one(reason, ok):
    assert (holder_problems(reason) == []) is ok, holder_problems(reason)


# ---- the list of the whole registry

@pytest.fixture(scope="module")
def survey():
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "effect_rows.json"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(HERE.parent / "src") + os.pathsep + env.get("PYTHONPATH", "")
        r = subprocess.run([sys.executable, str(HERE / "mcp_effect_row_survey.py"), str(out)],
                           env=env, cwd=str(HERE), capture_output=True, text=True, timeout=900)
        assert r.returncode == 0, f"the survey did not run:\n{r.stderr[-3000:]}"
        return json.loads(out.read_text())


def _writers(survey, surface):
    return {R.bare(n) for n, t in survey.items() if t["writes"] and t["surface"] == surface}


def judged(survey) -> set:
    """The writers somebody without the right can ask: RIGHT's, and every writer of the administrators' server but those
    NOT_JUDGED names (its sign-in step)."""
    return set(WM.RIGHT) | (_writers(survey, "admin") - set(WM.NOT_JUDGED))


def test_every_writer_of_the_public_server_is_judged_once(survey):
    public = _writers(survey, "public")
    assert len(public) > 200, f"the survey found {len(public)} writers of the public server: the reader is wrong"
    both = sorted(set(WM.RIGHT) & set(WM.NOT_JUDGED))
    assert not both, f"in RIGHT and in NOT_JUDGED: {both}"
    unsaid = sorted(public - set(WM.RIGHT) - set(WM.NOT_JUDGED))
    assert not unsaid, f"{len(unsaid)} writer(s) of the public server: say who may, or why nobody can ask without the right: {unsaid}"
    stray = sorted(set(WM.RIGHT) - public)
    assert not stray, f"RIGHT names no writer of the public server (an administrators' tool has ADMIN_RIGHT): {stray}"
    stray = sorted(set(WM.NOT_JUDGED) - public - _writers(survey, "admin"))
    assert not stray, f"NOT_JUDGED names no writer (a reader, or no tool): {stray}"
    for table in (WM.RIGHT, WM.NOT_JUDGED):
        for name, sentence in table.items():
            assert len(sentence.split()) >= 3, f"{name}: say it in a sentence"


def test_every_row_names_a_writer_with_a_right_one_and_a_function_that_calls_it(survey):
    may = judged(survey)
    for name, where in WM.ROWS.items():
        assert name in may, f"{name}: not a writer somebody without the right can ask (RIGHT or the administrators' server)"
        assert row_problem(where, name) == "", row_problem(where, name)


def held_offline(survey) -> set:
    """The writers an offline test holds: every one of the administrators' server (ADMIN_HELD), and OFFLINE's (OFFLINE_HELD)."""
    return ((_writers(survey, "admin") if (HERE / WM.ADMIN_HELD).is_file() else set())
            | (set(WM.OFFLINE) if (HERE / WM.OFFLINE_HELD).is_file() else set()))


def route_matches(route: str, request: str) -> bool:
    """'POST /a/{x}/b' matches the survey's 'POST /a/999999/b'."""
    method, _, template = route.partition(" ")
    pattern = "^" + method + " " + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(template)) + "/?$"
    return re.match(pattern, request) is not None


def test_route_matches_reads_the_template():
    assert route_matches("POST /a/{x}/b", "POST /a/999999/b")
    assert not route_matches("POST /a/{x}/b", "PUT /a/999999/b")
    assert not route_matches("POST /a/{x}/b", "POST /a/9/9/b")
    assert not route_matches("POST /a/{x}/b", "POST /a/9/bc")


def test_the_offline_tests_exist_and_hold_the_route_each_tool_asks(survey):
    for file in (WM.ADMIN_HELD, WM.OFFLINE_HELD):
        assert (HERE / file).is_file(), f"{file} is named as an offline test and is not in tests/"
    may = judged(survey)
    for name, route in WM.OFFLINE.items():
        assert name in may, f"{name}: OFFLINE holds only writers somebody without the right can ask"
        asked = (survey.get("theprotocol_" + name) or {}).get("requests") or []
        assert any(route_matches(route, rq) for rq in asked), \
            f"{name}: OFFLINE holds {route}, and the tool asks {asked}: hold the route it asks"


def test_the_list_is_the_census_both_ways(survey):
    found = sorted(judged(survey) - set(WM.ROWS) - held_offline(survey))
    census = json.loads(CENSUS.read_text())["without"]
    new = sorted(set(found) - set(census))
    gone = sorted(set(census) - set(found))
    assert not new, (f"{len(new)} writer(s) can be asked by somebody without the right and have no row that asks so: "
                     f"{', '.join(new)}")
    assert not gone, f"{len(gone)} writer(s) got their row: take them off {CENSUS.name}: {', '.join(gone)}"
    assert census == sorted(census)


# ---- 91-MT group 6: the same person with a weaker credential, where the act is done signed in only

# the doors' MCP tools by name (the order's note, group 6: 8 of the 40 doors), and the three room tools whose own words
# answer a key at the routes' signed-in-only dependency (mcp/tools_agent._chat_request, signed_in_only)
WEAKER_NAMED = {"decideChatApproval", "placeFundsHold", "renewFundsHold", "releaseFundsHold", "escalateFundsHold",
                "grantSupportReview", "revokeSupportReview", "updateOrganization"}
WEAKER_KEY_WORDED = {"actInChatRoom", "chatRoomLinks", "changeChatMessage"}
_NO_ROW = re.compile(r"\Ano (live )?row: ")


def weaker_problems(text: str) -> list:
    """A WEAKER entry names a row that exists (<module>.<function> among the rows), or says it has none and why; every
    holder it names exists."""
    problems = holder_problems(text)
    rows = [(m, f) for m, f in _HOLDER_ROW.findall(text) if any((d / f"{m}.py").is_file() for d in ROW_DIRS)]
    if not rows and not _NO_ROW.match(text):
        problems.append("names no row and does not say why it has none")
    return problems


def test_91mt_every_tool_at_a_weaker_credentials_door_has_a_row_or_a_reason():
    from agentvault_registry.mcp import server, server_admin
    assert WM.WEAKER_DOORS == 40
    assert set(WM.WEAKER) == WEAKER_NAMED | WEAKER_KEY_WORDED, set(WM.WEAKER) ^ (WEAKER_NAMED | WEAKER_KEY_WORDED)
    known = set(server.TOOL_DISPATCH) | set(server_admin.ADMIN_TOOL_DISPATCH)
    assert not [t for t in WM.WEAKER if f"theprotocol_{t}" not in known]
    bad = {tool: p for tool, text in WM.WEAKER.items() if (p := weaker_problems(text))}
    assert not bad, bad


@pytest.mark.parametrize("text,ok", [
    ("earned_ad_chat_tools._sent_with: the run's own key decides; it reads pending", True),
    ("earned_ad_chat_tools._sent_whit: the run's own key decides; it reads pending", False),
    ("no row: the MCP layer refuses an agent's token first", True),
    ("no live row: tests/test_funds_hold_v0683_db.py holds it", True),
    ("no live row: tests/test_funds_hold_v0699_db.py holds it", False),
    ("the key is refused somewhere", False),
])
def test_91mt_the_weaker_check_tells_a_row_or_a_reason_from_neither(text, ok):
    assert (weaker_problems(text) == []) is ok, weaker_problems(text)


def test_91mt_the_room_key_legs_hold_the_words_the_tools_say():
    from agentvault_registry.api_tests.federation_suite.tests import test_room_doors_v0690_federation as doors
    from agentvault_registry.mcp import tools_agent as ta
    assert doors.KEY_CANNOT and doors.KEY_CANNOT in ta.KEY_CANNOT
    src = Path(ta.__file__).read_text(encoding="utf-8")
    for op in sorted(WEAKER_KEY_WORDED):
        assert re.search(rf'op_name="{op}", signed_in_only=True', src), f"{op} no longer words a key's refusal itself"
