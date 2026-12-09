#!/usr/bin/env python3
"""The two generated pages of the docs' Reference section (§DOCSOURCE, 2026-10-16), written into the one doc source,
static/new_registry_frontend/src/assets/docs/reference/:

  api.md        every public, agent and developer route of the registry, from its own OpenAPI description
  mcp-tools.md  every tool of the public MCP server, from its own tool list

Step 1, inside a registry image of the release (the app is imported, nothing is served, no database is touched); to
generate from corrected source texts, mount the source over the image's and pass -e SOURCE_REF=<short commit>:

    docker run --rm --network none -e DATABASE_URL=postgresql+asyncpg://x:x@localhost:5432/x \\
      -e API_KEY_SECRET=<any 32 or more characters> -v <this folder>:/gen:ro --entrypoint python <image> \\
      /gen/gen_reference_docs.py --dump > dump.json

Step 2, anywhere:

    python3 gen_reference_docs.py --from-dump dump.json [--out <the doc folder>/reference]

The drift check (V0669 B2-e): `--check`, inside the image on a source tree, dumps in-process and compares the two committed pages with what that dump writes (the line that names
the source commit aside); exit 1 and the first differing line when they differ. tests/test_reference_docs_v0669.py runs it, so a tool or a route added without regenerating
the pages fails the suite.

Left out on purpose, and said so on each page: admin routes and tools, the routes registries call each other on
(mTLS or the federation licence), internal routes, the MCP transport routes (their own page), and the euro purchase
function (the routes
under /api/v1/fiat and the MCP fiat tools): it is switched off on the public network.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

DOCS_REFERENCE = (Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "static" / "new_registry_frontend"
                  / "src" / "assets" / "docs" / "reference")
SWAGGER = "https://api.theprotocol.cloud/docs"
SPEC_URL = "https://api.theprotocol.cloud/openapi.json"
LABELS = {"DeveloperJWT": "developer", "DeveloperLogin": "developer", "AgentJWT": "agent", "APIKey": "developer",
          "BootstrapToken": "bootstrap"}
PEER = {"mTLSPeer", "FederationLicense"}
SWITCHED = ("> Locks and their payout program are switches per registry (`STAKING_ENABLED`, `STAKING_REWARDS_ENABLED`), "
            "off on the public network: there these routes refuse or answer empty. A payout program, where an operator "
            "switches one on, is discretionary and paid in platform units; no return is promised.")
NOTES = {"staking": SWITCHED, "tokenomics": SWITCHED,
         "teg": "> The payout and lock routes under `/teg` follow the same switches as `/staking`: off on the public "
                "network."}
CATEGORY = {"core": "Core", "discovery": "Discovery", "wallet": "Wallet", "payments-a2a": "A2A payments", "exchange": "AGORA (organisation points)",
            "guild": "The Guild", "governance": "Governance", "chat": "OurChat", "organizations": "Organizations", "contracts": "Contracts",
            "disputes": "Disputes", "locks-bonds": "Locks and bonds (a switch per registry)", "code-governance": "Governed code", "workflows": "Workflows and their templates",
            "quantum": "Quantum workloads", "identity-keys": "Identity and keys", "zkp-attestations": "Attestations and ZKP", "reputation-trust": "Reputation and trust",
            "agents": "Agents", "cicd-bundles": "CI/CD and bundles", "webhooks": "Webhooks", "operators-frames": "Operators and frames", "account-security": "Account and security",
            "notifications-support": "Notifications and support", "flares-achievements": "Flares and achievements", "other": "Other",
            # before V0669 (a dump from an older release still draws under these)
            "account": "Account", "identity": "Identity", "dev-lifecycle": "Developer lifecycle", "staking-rewards": "Locks (a switch per registry)"}
TIER_LABEL = {"T0": "none (it issues the agent token)", "T1": "public", "T2": "agent", "T3": "developer"}


def dump() -> dict:
    """inside the image: the app's OpenAPI description and the public MCP server's tools"""
    os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", "/tmp/prom")
    os.makedirs(os.environ["PROMETHEUS_MULTIPROC_DIR"], exist_ok=True)
    sys.path.insert(0, "/app/src")
    from agentvault_registry.main import app
    from agentvault_registry.core.registry_identity import BUNDLED_IMAGE_TAG
    from agentvault_registry.mcp import server as s
    from agentvault_registry.mcp import tool_categories as tc
    from agentvault_registry.mcp import tool_switches as ts
    from fastapi.routing import APIRoute

    def needs_admin(dep) -> bool:
        """an admin check anywhere in the route's dependency tree (require_admin_flag, admin_credential, ...)"""
        def name(call) -> str:   # a function, a closure, or a callable class instance (which has no __qualname__ of its own)
            return (getattr(call, "__qualname__", None) or type(call).__qualname__ or "").lower()
        return dep is not None and any("admin" in name(d.call) or needs_admin(d) for d in dep.dependencies)

    try:   # FastAPI 0.14x includes routers lazily: the effective routes (full path, dependant) come from iter_route_contexts
        from fastapi.routing import iter_route_contexts
        def ctx(c):   # a plain Starlette route (a mount, a static path) has no dependant: never an API route
            try:
                return (c.path_format, c.methods, c.dependant)
            except AttributeError:
                return None
        contexts = [x for x in map(ctx, iter_route_contexts(app.routes)) if x]
    except ImportError:
        contexts = [(r.path_format, r.methods, r.dependant) for r in app.routes if isinstance(r, APIRoute)]
    admin_routes = sorted({f"{m} {path}" for path, methods, dep in contexts if needs_admin(dep) for m in (methods or ())})
    tools = [{"name": t.get("name"), "description": t.get("description", ""),
              "required": (t.get("inputSchema") or {}).get("required", [])}
             # the tools a client is TOLD of under the dump's switches (W3: tools/list filters by them), as app.openapi()
             # documents only the routes those switches serve; a dump run with production's switches documents production
             for t in ts.filter_listed(s.ALL_TOOL_SCHEMAS) if isinstance(t, dict) and t.get("name")]
    listed = {t["name"].removeprefix("theprotocol_") for t in tools}
    per = {}
    for short in listed:
        per[tc.PUBLIC_TOOL_CATEGORIES.get(short, "other")] = per.get(tc.PUBLIC_TOOL_CATEGORIES.get(short, "other"), 0) + 1
    # V0669 T7: the buckets ?toolsets= takes and the presets ?profile= takes, named and described by the server's own tables, with how many tools each lists under the dump's switches
    buckets = [{"name": n, "description": d, "count": per.get(n, 0)} for n, d in tc.PUBLIC_BUCKETS.items()]
    presets = [{"name": n, "description": d, "count": len({m for m in members if m in listed})} for n, (d, members) in tc.PUBLIC_OVERLAY_BUCKETS.items()]
    legacy = {n: sorted(v) for n, v in tc.LEGACY_BUCKET_ALIASES.items()}
    return {"version": BUNDLED_IMAGE_TAG, "source": os.environ.get("SOURCE_REF", ""), "openapi": app.openapi(), "tools": tools,
            "buckets": buckets, "presets": presets, "legacy_buckets": legacy, "fiat_unlisted": len(ts.NEEDS_FIAT),
            "admin_routes": admin_routes,
            "tier2": sorted(s.TIER2_TOOLS),
            "tier3": sorted(s.TIER3_TOOLS), "categories": dict(tc.PUBLIC_TOOL_CATEGORIES)}


def cell(text: str) -> str:
    return " ".join((text or "").split()).replace("|", "\\|")


def first_sentence(text: str, limit: int = 220) -> str:
    t = " ".join((text or "").split())
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    t = m.group(1) if m else t
    return t if len(t) <= limit else t[: limit - 1].rsplit(" ", 1)[0] + "…"


def provenance(d: dict, what: str) -> str:
    """where the page comes from: the release's own description, or that release's routes with texts corrected since"""
    if d.get("source"):
        return (f"Generated from {what} of `{d['version']}` (the release the production frames run), with the texts as "
                f"corrected since in AgentVault `{d['source']}`; those corrections reach the servers with the next release. ")
    return f"Generated from {what} at `{d['version']}`. "


def api_page(d: dict) -> str:
    spec, version = d["openapi"], d["version"]
    groups: dict[str, list] = defaultdict(list)
    left = {"admin": 0, "peer": 0, "internal": 0, "mcp": 0, "fiat": 0}
    admin_routes = set(d.get("admin_routes", []))
    for path, item in spec.get("paths", {}).items():
        for method, op in item.items():
            if not isinstance(op, dict):
                continue
            schemes = {k for s in (op.get("security") or []) for k in s}
            summary = op.get("summary") or ""
            if (f"{method.upper()} {path}" in admin_routes or "AdminDeveloperJWT" in schemes or "admin" in path.split("/")
                    or summary.lower().startswith("admin ") or "(admin" in summary.lower()):
                left["admin"] += 1
                continue
            if schemes & PEER:
                left["peer"] += 1
                continue
            if "internal" in path.split("/") or path.startswith("/api/v1/sandbox/"):
                left["internal"] += 1
                continue
            if path.startswith("/mcp"):
                left["mcp"] += 1
                continue
            if path.startswith("/api/v1/fiat"):
                left["fiat"] += 1
                continue
            seg = path.split("/")
            group = seg[3] if path.startswith("/api/v1/") and len(seg) > 3 else (seg[1] or "root")
            # V0652 (ai): a route may name who may actually call it (x-callers): the support routes take the shared
            # actor resolver, so their security lists the agent token too, and every one of them refuses an agent
            cred = sorted(op.get("x-callers") or {LABELS.get(k, k) for k in schemes}) or ["public"]
            groups[group].append((path, method.upper(), summary, " or ".join(cred)))
    n = sum(len(v) for v in groups.values())
    out = ["# API Reference", "",
           provenance(d, "the registry's own OpenAPI description") + "The page is written by "
           "`agentvault_registry/scripts/gen_reference_docs.py`; do not edit it, regenerate it. "
           f"{n} routes in {len(groups)} groups.", "",
           f"Each route's parameters, request bodies and answers are in the interactive description every registry serves: "
           f"[api.theprotocol.cloud/docs]({SWAGGER}), machine-readable at [openapi.json]({SPEC_URL}); on your own "
           "registry, `<your-registry-url>/docs`.", "",
           "**Credentials.** *public*: none. *developer*: a developer token (`POST /api/v1/auth/login`) or an API key "
           "(`Authorization: Bearer avreg_…`). *agent*: an agent token (`POST /api/v1/auth/agent/token`). *bootstrap*: the "
           "five-minute token that creates an agent (`POST /api/v1/onboard/bootstrap/request-token`).", "",
           f"**Left out:** {left['admin']} admin routes, {left['peer']} routes registries call each other on (mTLS or the "
           f"federation licence), {left['internal']} internal routes (in-network lookups and the sandbox proxies), "
           f"{left['mcp']} MCP transport routes (see the MCP Tool Catalog) and {left['fiat']} routes "
           "under `/api/v1/fiat`: the fiat on-ramp, switched off on the public network.", ""]
    for g in sorted(groups):
        rows = sorted(groups[g])
        out += [f"## {g} ({len(rows)})", ""]
        if g in NOTES:
            out += [NOTES[g], ""]
        out += ["| Method | Path | What it does | Credential |", "|---|---|---|---|"]
        out += [f"| {m} | `{p}` | {cell(s)} | {c} |" for p, m, s, c in rows]
        out.append("")
    return "\n".join(out)


def mcp_page(d: dict) -> str:
    version, cats = d["version"], d["categories"]
    t2, t3 = set(d["tier2"]), set(d["tier3"])
    groups: dict[str, list] = defaultdict(list)
    fiat_listed = 0       # a dump from before V0669 T7 lists the fiat tools: they are counted and never drawn
    for t in d["tools"]:
        short = t["name"].removeprefix("theprotocol_")
        cat = cats.get(short, "other")
        if cat == "fiat":
            fiat_listed += 1
            continue
        tier = "T0" if short == "getAgentToken" else ("T2" if t["name"] in t2 or short in t2 else
                                                      "T3" if t["name"] in t3 or short in t3 else "T1")
        groups[cat].append((t["name"], TIER_LABEL[tier], first_sentence(t["description"])))
    fiat = fiat_listed + int(d.get("fiat_unlisted", 0))     # V0669 T7: where the on-ramp is off the six are not listed at all; the server's own set says how many
    n = sum(len(v) for v in groups.values())
    desc = {b["name"]: b["description"] for b in d.get("buckets", [])}
    presets = d.get("presets", [])
    out = ["# MCP Tool Catalog", "",
           provenance(d, "the public MCP server's own tool list") + "The page is written by "
           "`agentvault_registry/scripts/gen_reference_docs.py`; do not edit it, regenerate it. "
           f"{n} tools in {len(groups)} groups.", "",
           "**Connect.** Every registry serves the public MCP server at `<registry>/mcp/rpc` (JSON-RPC 2.0), "
           "`<registry>/mcp/sse` and `<registry>/mcp`. Each tool's full input schema is in the server's `tools/list` answer.", "",
           "**Choosing what is listed** (a query parameter or the header beside it; the query wins; an unknown name is an error, not a silent empty list):", "",
           "- `?mode=gateway` (`X-MCP-Mode`): the core tools plus the discovery tools (`listToolsets`, `searchTools`, `describeTools`, `invokeTool`).",
           "- `?mode=learned` (`X-MCP-Mode`): the gateway listing plus the groups your account loaded (`enableToolset`) or used through `invokeTool` before, and your "
           "session's own selection; a group unused for 60 days drops out. No credential lists the gateway listing; while learning is on, a credential the server does not take is refused.",
           "- `?toolsets=a,b` (`X-MCP-Toolsets`): chosen groups only, the group names below (a preset name works here too); `core` is always listed with them.",
           ] + (["- `?profile=<preset>` (`X-MCP-Profile`): a preset for a job, listed in the next section; it combines with `?toolsets=`."] if presets else []) + [
           "- `?tier=mine` (`X-MCP-Tier`): only the tools your credential can call: no credential (or one the server does not take) lists the public tools, an agent token adds the "
           "agent tools, a developer credential the developer tools and the agent tools too (each takes an `agent_jwt` argument).",
           "- `?schemas=compact` (`X-MCP-Schemas`): each tool's first sentence and a bare argument list; `describeTools` gives one tool's whole description and schema.",
           "- No parameters: the whole catalog, as before.", "",
           "A tool that is not listed still runs when called by its name, and its route answers with its own sentence where a switch is off: listing is what a client is told, "
           "never what it may try.", ""]
    legacy = d.get("legacy_buckets") or {}
    if legacy:
        out += ["Group names before V0669 still select what they held, through the groups those tools moved to: " + "; ".join(
            f"`{k}` selects {', '.join('`' + x + '`' for x in v)}" for k, v in sorted(legacy.items())) + ". Move to the group names below.", ""]
    out += ["**Credentials.** *public*: none. *agent*: an agent token, passed as `agent_jwt` or in the `Authorization` "
            "header (`getAgentToken` issues one). *developer*: a developer token or an API key in the `Authorization` "
            "header.", "",
            f"**Left out:** {fiat} tools of the fiat on-ramp, switched off on the public network (they are listed only where `FIAT_ONRAMP_ENABLED` is on), and the "
            "administrators' MCP server (a separate surface).", ""]
    if presets:
        out += ["## Presets (`?profile=`)", "", "A preset adds a set of tools for a job to what `?toolsets=` selects; a tool stays in its own group.", "",
                "| Preset | What it lists | Tools |", "|---|---|---|"]
        out += [f"| `{p['name']}` | {cell(p['description'])} | {p['count']} |" for p in sorted(presets, key=lambda x: x["name"])]
        out.append("")
    order = [b["name"] for b in d.get("buckets", []) if b["name"] in groups] + sorted(c for c in groups if c not in desc)
    seen = set()
    for c in [x for x in order if not (x in seen or seen.add(x))]:
        rows = sorted(groups[c])
        out += [f"## {CATEGORY.get(c, c)} ({len(rows)})", ""]
        if c in desc:
            out += [f"`?toolsets={c}`: {cell(desc[c]).rstrip('.')}.", ""]
        if c in ("staking-rewards", "locks-bonds"):
            out += [SWITCHED.replace("these routes", "these tools"), ""]
        out += ["| Tool | Credential | What it does |", "|---|---|---|"]
        out += [f"| `{name}` | {cred} | {cell(desc_)} |" for name, cred, desc_ in rows]
        out.append("")
    return "\n".join(out)


def _body(text: str) -> str:
    """A page without the sentence that names where it came from (the release and the source commit change with every build; the rest is what the source says)."""
    return re.sub(r"^Generated from .*?(?= The page is written by)", "Generated from <provenance>.", text, flags=re.M | re.S)


def check(out: Path, d: dict) -> list:
    """The pages in `out` against what `d` writes: [] when they are current, else one line per page that differs, naming the first line that does."""
    bad = []
    for name, text in (("api.md", api_page(d)), ("mcp-tools.md", mcp_page(d))):
        have = out / name
        want = _body(text + "\n")
        got = _body(have.read_text()) if have.exists() else None
        if got == want:
            continue
        a, b = (got or "").splitlines(), want.splitlines()
        i = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
        bad.append(f"{name} is not what the source writes: line {i + 1}: committed {a[i][:120]!r} vs generated {b[i][:120]!r}" if i < max(len(a), len(b)) and (i < len(a) and i < len(b))
                   else f"{name} is not what the source writes: {len(a)} lines committed, {len(b)} generated")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dump", action="store_true", help="inside the image: print the OpenAPI description and the tools")
    g.add_argument("--from-dump", help="write the two pages from a dump")
    g.add_argument("--check", action="store_true", help="inside the image: dump in-process and compare the committed pages with what it writes (exit 1 when they differ)")
    ap.add_argument("--out", default=str(DOCS_REFERENCE))
    a = ap.parse_args(argv)
    if a.dump:
        sys.stdout.write(json.dumps(dump()))
        return 0
    if a.check:
        problems = check(Path(a.out), json.loads(json.dumps(dump())))
        for p in problems:
            print("DRIFT:", p)
        print("the reference pages are current" if not problems else "regenerate them: --dump inside the release image, then --from-dump")
        return 1 if problems else 0
    d = json.load(open(a.from_dump))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in (("api.md", api_page(d)), ("mcp-tools.md", mcp_page(d))):
        (out / name).write_text(text + "\n")
        print(f"wrote {out / name} ({len(text)} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
