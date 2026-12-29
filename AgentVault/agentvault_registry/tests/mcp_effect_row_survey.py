"""V0690 90-MW (helper, not a test file): which MCP tools WRITE, and which of those have no row of the MCP tester that looks at
what they changed. Read from the code, offline.

Run in a fresh process (tests/test_mcp_effect_row_survey_90mw.py does this): it loads mcp_request_survey, which replaces httpx's
send for the whole process, so nothing leaves it.

    python mcp_effect_row_survey.py OUT.json [--md OUT.md]

1. Writes: every tool is called the way the request survey calls it (the required arguments, then every argument), and each request
   it sends is recorded with its method. A tool writes when it sends POST, PUT, PATCH or DELETE, or sends nothing at all in the
   survey, and its listing annotation does not call it read-only (mcp/tool_categories.is_read_only: a POST that searches is a read).
2. Rows, from the source of api_tests/contracts:
   - a contract (MCP_CONTRACTS) looks at the effect when it has side_effect_assert, expect_events, expect_audit_row or
     consistency_check; it is refusal only when it expects an error (or the tool is in FRAME_IDENTITY_REFUSAL_ONLY); skip_reason
     means never called; a tool without a contract gets DEFAULT_CONTRACT (the generic one);
   - a call in any other contracts module that names the tool: an effect or bug-find helper, a read that names the tool's row with
     verify_against=, or a step that asks for events looks at the effect; a refusal helper is a refusal row; a NOT MEASURED marker
     is a statement; any other call checks only that the call was taken (a success answer only);
   - api_tests/contracts/effect_rows.py: COUNTED (a later row reads the effect back; named there) and NOT_MEASURED (the reason,
     read and agreed in 90-MW).
3. Groups, the first that fits: effect, counted, reason, success answer only, refusal only, stated not measured, never called,
   generic contract only. A writer in one of the last five has no row that looks at its effect: "without". A statement the tester
   already makes (a contract's success_path_unmeasured, a NOT MEASURED marker) is shown with the tool but counts only once its
   sentence is in NOT_MEASURED: an older sentence may name no reason a row could not overcome. Also noted, not counted: whether the
   federation suite names the tool.
The AST reader cannot prove that each lifecycle reads the effect back: a call it files as a success answer only may be read later
under another tool's row. COUNTED is where such a row is named once it has been read.
"""
from __future__ import annotations

import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path

# mcp_request_survey refuses to load inside a test run (it replaces httpx's send for the whole process), and so does this
if "pytest" in sys.modules:
    raise RuntimeError("mcp_effect_row_survey runs in a process of its own: it loads mcp_request_survey, which replaces httpx's "
                       "send for the whole process, so a test starts it with subprocess and never imports it")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mcp_request_survey as SURVEY  # noqa: E402

from agentvault_registry.api_tests.contracts import effect_rows as ER  # noqa: E402
from agentvault_registry.api_tests.contracts import mcp_contracts as MC  # noqa: E402
from agentvault_registry.mcp import server, server_admin, tool_categories  # noqa: E402
from mcp_effect_row_rules import GROUPS, WITHOUT, WRITE_METHODS, bare, group_of, lifecycle_calls  # noqa: E402

CURRENT = [""]
SEEN: dict = {}


class Recording(list):
    """The request survey's capture list, also filed under the tool being called."""

    def append(self, rq):  # noqa: D401
        netloc = rq.url.netloc.decode() if isinstance(rq.url.netloc, bytes) else rq.url.netloc
        SEEN.setdefault(CURRENT[0], set()).add((rq.method, netloc, rq.url.path))
        super().append(rq)


def wrap(dispatch: dict) -> None:
    for name, fn in list(dispatch.items()):
        async def w(*a, __fn=fn, __name=name, **kw):
            CURRENT[0] = __name
            return await __fn(*a, **kw)
        dispatch[name] = w


def federation_names(names: set) -> set:
    root = Path(MC.__file__).parents[1] / "federation_suite"
    text = "\n".join(p.read_text(encoding="utf-8") for p in root.rglob("*.py"))
    return {n for n in names if f'"{bare(n)}"' in text or f'"{n}"' in text}


async def run() -> dict:
    SURVEY.CAPTURED = Recording()
    wrap(server.TOOL_DISPATCH)
    wrap(server_admin.ADMIN_TOOL_DISPATCH)
    reports = {s: await SURVEY.survey(s) for s in ("public", "admin")}
    names = set(reports["public"]) | set(reports["admin"])
    fed = federation_names(names)
    schemas = {sc["name"]: sc for sc in list(server.ALL_TOOL_SCHEMAS) + list(server_admin.ADMIN_TOOL_SCHEMAS)
               if isinstance(sc, dict) and "name" in sc}

    def writes_of(name: str) -> bool:
        reqs = SEEN.get(name, set())
        read_only = tool_categories.is_read_only(schemas.get(name, {"name": name}))
        return (bool({m for m, _h, _p in reqs} & WRITE_METHODS) or not reqs) and not read_only

    calls = lifecycle_calls(names, Path(MC.__file__).parent, readers={n for n in names if not writes_of(n)})
    refusal_only_ids = set(getattr(MC, "FRAME_IDENTITY_REFUSAL_ONLY", ()))
    batches = ER.declared_by_batches()
    tools = {}
    for surface, rep in reports.items():
        for name in rep:
            reqs = sorted(SEEN.get(name, set()))
            methods = sorted({m for m, _h, _p in reqs})
            c = MC.MCP_CONTRACTS.get(name)
            contract = ("none (DEFAULT_CONTRACT)" if c is None else
                        "skip" if c.skip_reason else
                        "effect" if (c.side_effect_assert or c.expect_events or c.expect_audit_row or c.consistency_check) else
                        "refusal" if c.expect_status not in ("success", "any") else "generic")
            if bare(name) in refusal_only_ids or name in refusal_only_ids:
                contract = "refusal"
            lc = calls.get(name, {"effect": [], "called": [], "refusal": [], "unmeasured": []})
            stated = (c.success_path_unmeasured or "") if c is not None else ""
            b = bare(name)
            kind, sentence = (("counted", ER.COUNTED[b]) if b in ER.COUNTED else ("reason", ER.NOT_MEASURED[b]) if b in ER.NOT_MEASURED
                              else batches.get(b, ("", "")))
            group = group_of(contract, lc, kind, bool(stated or lc["unmeasured"]))
            writes = writes_of(name)
            tools[name] = {
                "surface": surface, "area": tool_categories.get_category(name, is_admin=(surface == "admin")),
                "writes": writes,
                "writes_by": "request" if set(methods) & WRITE_METHODS else "annotation (the survey's call sent nothing)" if not reqs else "",
                "requests": [f"{m} {p}" for m, _h, p in reqs][:6], "contract": contract, "group": group,
                "without": writes and group in WITHOUT,
                "declared": f"{kind}: {sentence}" if kind else "",
                "stated": stated[:240] or (f"NOT MEASURED marker at {lc['unmeasured'][0]}" if lc["unmeasured"] else ""),
                "rows": {k: v[:4] for k, v in lc.items()}, "federation_suite": name in fed,
            }
    return tools


def markdown(tools: dict) -> str:
    """The list by surface and area: the writers without a row that looks at their effect, with their group."""
    w = {n: t for n, t in tools.items() if t["writes"]}
    lines = [f"{len(tools)} tools, {len(w)} write, {sum(1 for t in w.values() if t['without'])} of those without a row that looks at the effect",
             "", "| group | writers |", "|---|---|"]
    for g in GROUPS:
        lines.append(f"| {g} | {sum(1 for t in w.values() if t['group'] == g)} |")
    by = defaultdict(lambda: defaultdict(list))
    for n, t in w.items():
        if t["without"]:
            by[f"{t['surface']}/{t['area']}"][t["group"]].append(bare(n))
    for area, groups in sorted(by.items(), key=lambda kv: (kv[0].split("/")[0], -sum(map(len, kv[1].values())), kv[0])):
        lines += ["", f"## {area}: {sum(map(len, groups.values()))}"]
        for g in GROUPS[4:]:
            if groups.get(g):
                lines.append(f"- {g} ({len(groups[g])}): {', '.join(sorted(groups[g]))}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    out = asyncio.run(run())
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1, sort_keys=True, default=str), encoding="utf-8")
    if "--md" in sys.argv:
        Path(sys.argv[sys.argv.index("--md") + 1]).write_text(markdown(out), encoding="utf-8")
    w = [t for t in out.values() if t["writes"]]
    print(f"{len(out)} tools, {len(w)} write, {sum(1 for t in w if t['without'])} of those without a row that looks at the effect")
