"""89-MT5 (helper, not a test file): does every literal tool call of the tester's lifecycles bind to its tool?

A lifecycle's offline test answers from a script, so a call that leaves out a required argument, or names one the tool
does not have, is green offline and fails only on a live run. This reads the source of api_tests/contracts: every call
that names a tool (a literal, or a module constant holding one) and hands it a dict written out with literal keys, and
binds those keys to the real function as the dispatcher would (server._handle_tools_call).

    python mcp_lifecycle_call_survey.py OUT.json
"""
from __future__ import annotations

import ast
import importlib
import inspect
import json
import sys
from pathlib import Path

from agentvault_registry.api_tests import contracts
from agentvault_registry.mcp import server, server_admin


def signature_of(tool: str):
    if tool in server_admin.ADMIN_TOOL_DISPATCH:
        return server_admin.ADMIN_TOOL_DISPATCH[tool], tool not in server_admin.ADMIN_NO_AUTH_TOOLS, False
    fn = server.TOOL_DISPATCH.get(tool)
    return fn, tool in server.AUTH_REQUIRED_TOOLS, tool in server.TIER2_TOOLS


def problem(tool: str, keys, complete: bool):
    """None when the call binds. `complete`: the dict is written out whole (no ** in it), so a missing one is missing."""
    fn, context, tier2 = signature_of(tool)
    if fn is None:
        return None
    given = [k for k in keys if k != "capability_token" and not (tier2 and k == "agent_jwt")]
    lead = (object(),) if context else ()
    sig = inspect.signature(fn)
    try:
        (sig.bind if complete else sig.bind_partial)(*lead, **{k: None for k in given})
    except TypeError as e:
        return str(e)
    return None


# helpers that name a tool only to label what they read in its table (89-MT13's read-backs): the dict after the query is the
# query's own parameters, and no tool is called
READS_ONLY = frozenset({"_read_back"})


def calls(tree: ast.AST, names: dict):
    """(line, tool, keys, written out whole) for each call whose argument dict stands right after the tool's name, or
    one later when a phase stands between (rpc(tool, args), step(rpc, parse, tool, "1", args)). A dict further on is a
    row's evidence."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or getattr(node.func, "attr", "") in ("get", "pop", "setdefault"):
            continue
        if READS_ONLY & {getattr(node.func, "attr", ""), getattr(node.func, "id", "")}:
            continue
        for i, arg in enumerate(node.args):
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("theprotocol_"):
                tool = arg.value
            elif isinstance(arg, ast.Name) and arg.id in names:
                tool = names[arg.id]
            else:
                continue
            after = node.args[i + 1:i + 3]
            if len(after) == 2 and not (isinstance(after[0], ast.Constant) and isinstance(after[0].value, str)):
                after = after[:1]
            for found in after:
                if isinstance(found, ast.Dict):
                    keys = [k.value for k in found.keys if isinstance(k, ast.Constant)]
                    yield node.lineno, tool, keys, all(isinstance(k, ast.Constant) for k in found.keys)
                    break
            break


def main() -> dict:
    seen, bad = 0, []
    for path in sorted(Path(contracts.__path__[0]).glob("*.py")):
        module = importlib.import_module(f"{contracts.__name__}.{path.stem}")
        names = {k: v for k, v in vars(module).items() if isinstance(v, str) and v.startswith("theprotocol_")}
        for line, tool, keys, complete in calls(ast.parse(path.read_text(encoding="utf-8")), names):
            seen += 1
            why = problem(tool, keys, complete)
            if why:
                bad.append([path.name, line, tool, why])
    return {"seen": seen, "bad": bad}


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(main(), indent=1), encoding="utf-8")
