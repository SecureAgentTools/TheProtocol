"""V0671 71-A5 (Guild gwo_b3c2d8fd8b37fe5ef3651509; design DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "the auditor preset"): the `auditor-readonly` MCP preset
and the grant-scoped tools it lists.

The audit grant (71-A1) gives an outside auditor a closed, logged read under a scope. Its routes are GET /api/v1/audit-grants (the grants about me and the ones I hold),
/api/v1/audit-grants/{grant_id} (one grant with its read log), /api/v1/audit/{grant_id} (the reads the grant serves) and /api/v1/audit/{grant_id}/{read_name} (one read, logged
before it is served). The MCP surface for an auditor is those four reads, as four developer-credential tools, and a preset that lists only them (beside the scout preset, judged
by each tool's readOnlyHint, never by its name). Issuing and revoking a grant are writes of the audited side and are no tool here.

Pinned:
  * the preset exists beside scout-readonly, is a read-only preset, lists exactly the four tools and every one of them reads (its annotation says so), and no write is in it;
  * where AUDIT_GRANTS_MODE is off the four are not listed (the routes answer 404: a listed door that never opens), where it is on they are; a tool that is not listed is still
    refused by its route with the route's own sentence;
  * each tool's schema equals its route: the properties are the route's path parameters and nothing else, all required (except where the route has none), and the read name's
    choices are the closed read lists the service holds (a read added to the service is a choice here with no edit of this file);
  * every read of data is under a grant: a blank grant id is refused before any call, and the path is built from it percent-encoded;
  * all four are a developer's tools (tier 3), in the audit tier sets and the dispatch.
Controls (each fails when what it guards is wrong): a write tool is not read-only; a doctored schema (a choice dropped, a parameter renamed, one added) is refused by the comparator;
a read added to the service appears among the choices of a schema built after it.
"""
from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Dict, List

import pytest

from agentvault_registry.mcp import audit as mcp_audit
from agentvault_registry.mcp import server
from agentvault_registry.mcp import tool_categories as tc
from agentvault_registry.mcp import tool_switches as ts
from agentvault_registry.mcp import tools_audit as ta
from agentvault_registry.routers import audit_grants as router
from agentvault_registry.services import audit_grants as ag

P = "theprotocol_"
TOOLS = {P + n for n in ("listAuditGrants", "getAuditGrant", "listAuditGrantReads", "getAuditGrantRead")}
EXPECT = {
    P + "listAuditGrants": ("GET", "/api/v1/audit-grants"),
    P + "getAuditGrant": ("GET", "/api/v1/audit-grants/{grant_id}"),
    P + "listAuditGrantReads": ("GET", "/api/v1/audit/{grant_id}"),
    P + "getAuditGrantRead": ("GET", "/api/v1/audit/{grant_id}/{read_name}"),
}
AUTH = SimpleNamespace(auth_type="developer", raw_token="dev-jwt")


def _schema(name: str) -> dict:
    found = [s for s in server.ALL_TOOL_SCHEMAS if s.get("name") == name]
    assert len(found) == 1, f"{name}: {len(found)} schemas"
    return found[0]


def _route_methods(path: str) -> set:
    out = set()
    for r in router.router.routes:
        if getattr(r, "path", None) == path:
            out |= set(r.methods or ())
    return out


def route_mismatches(schema: dict, path: str, choices: List[str]) -> List[str]:
    """What differs between a tool's input schema and the route it calls: the properties are the path parameters, all required, the read name's choices the closed lists.
    V0683 83-GR: the read tool also takes `params`, a ledger read's question (the route's query), never required."""
    out = []
    params = re.findall(r"\{(\w+)\}", path)
    props = (schema.get("inputSchema") or {}).get("properties") or {}
    req = (schema.get("inputSchema") or {}).get("required") or []
    query = {"params"} if schema.get("name") == "theprotocol_getAuditGrantRead" else set()
    if sorted(set(props) - query) != sorted(params) or not query <= set(props):
        out.append(f"properties {sorted(props)} != the route's path parameters {sorted(params)}")
    if sorted(req) != sorted(params):
        out.append(f"required {sorted(req)} != {sorted(params)}")
    if "read_name" in params and sorted(props.get("read_name", {}).get("enum") or []) != sorted(choices):
        out.append("the read name's choices are not the service's closed lists")
    return out


def _choices() -> List[str]:
    return sorted({n for reads in ag.READS.values() for n in reads})


# --- the preset ---------------------------------------------------------------------------------------------------------------------

def test_the_preset_exists_beside_the_scout_preset_and_is_a_read_only_preset():
    assert "auditor-readonly" in tc.PUBLIC_OVERLAY_BUCKETS and "scout-readonly" in tc.PUBLIC_OVERLAY_BUCKETS
    assert "auditor-readonly" in tc.READ_ONLY_PRESETS and "scout-readonly" in tc.READ_ONLY_PRESETS
    assert "auditor-readonly" not in tc.PUBLIC_BUCKETS, "a preset is an overlay, never a primary bucket"


def test_the_preset_lists_exactly_the_four_tools_and_each_one_reads():
    members = {P + n for n in tc.PUBLIC_OVERLAY_BUCKETS["auditor-readonly"][1]}
    assert members == TOOLS, members ^ TOOLS
    for n in TOOLS:
        assert tc.is_read_only(_schema(n)), f"{n} is in a read-only preset and its annotation does not say it reads"
        assert (_schema(n).get("annotations") or {}).get("readOnlyHint") is True, n


def test_selecting_the_preset_lists_only_reads_and_the_four_among_them():
    sel, unknown = tc.parse_toolsets("auditor-readonly")
    assert unknown == [] and "auditor-readonly" in sel
    listed = tc.filter_schemas(server.ALL_TOOL_SCHEMAS, sel)
    names = {x["name"] for x in listed}
    assert TOOLS <= names
    bad = [x["name"] for x in listed if not tc.is_read_only(x)]
    assert not bad, f"a write in a read-only preset: {bad}"


def test_no_write_of_the_grant_is_a_tool_here():
    names = {s["name"] for s in server.ALL_TOOL_SCHEMAS}
    for n in ("issueAuditGrant", "revokeAuditGrant", "returnAuditGrant", "createAuditGrant", "deleteAuditGrant"):
        assert P + n not in names, n


def test_the_four_sit_in_account_security_and_the_preset_names_them_apart_from_the_rest_of_that_bucket():
    """Access to your account is account security; the landing page states the number of buckets, so no new primary bucket. The preset names its four members: it never
    takes the whole bucket (the API keys, the 2FA tools and the rest of account-security are not an auditor's)."""
    for n in TOOLS:
        assert tc.PUBLIC_TOOL_CATEGORIES[n[len(P):]] == "account-security"
    in_bucket = {n for n, b in tc.PUBLIC_TOOL_CATEGORIES.items() if b == "account-security"}
    assert len(in_bucket) > 4, "account-security holds more than the four: the preset must name its members, never take the bucket"


# --- listing follows the switch -------------------------------------------------------------------------------------------------------

def test_where_the_switch_is_off_the_four_are_not_listed_and_where_it_is_on_they_are(monkeypatch):
    monkeypatch.delenv("AUDIT_GRANTS_MODE", raising=False)
    assert not any(ts.listed(n) for n in TOOLS)
    names_off = {s["name"] for s in ts.filter_listed(server.ALL_TOOL_SCHEMAS)}
    assert not (TOOLS & names_off)
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    assert all(ts.listed(n) for n in TOOLS)
    names_on = {s["name"] for s in ts.filter_listed(server.ALL_TOOL_SCHEMAS)}
    assert TOOLS <= names_on


def test_CONTROL_an_unrelated_tool_is_listed_whatever_the_audit_switch_says(monkeypatch):
    monkeypatch.delenv("AUDIT_GRANTS_MODE", raising=False)
    assert ts.listed(P + "getMyBalance") and ts.listed(P + "discoverAgents")


# --- tiers and dispatch ---------------------------------------------------------------------------------------------------------------

def test_all_four_are_a_developers_tools_in_the_audit_sets_and_the_dispatch():
    for n in TOOLS:
        assert n in server.TIER3_TOOLS and n not in server.TIER2_TOOLS, n
        assert n in server.AUTH_REQUIRED_TOOLS, n
        assert n in mcp_audit._TIER_3_TOOLS, f"{n} would read tier 'unknown' in the audit rows"
        assert n in server.TOOL_DISPATCH, n


# --- each tool's schema equals its route ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(EXPECT))
def test_each_tools_route_exists_with_that_method_and_its_schema_equals_it(name):
    method, path = EXPECT[name]
    assert method in _route_methods(path), f"{name}: no {method} {path} in the audit routes"
    assert route_mismatches(_schema(name), path, _choices()) == [], name


def test_the_read_names_choices_are_the_service_lists_and_not_a_copy():
    enum = _schema(P + "getAuditGrantRead")["inputSchema"]["properties"]["read_name"]["enum"]
    assert enum and sorted(enum) == _choices()
    assert {"members", "agents", "account", "transactions"} <= set(enum), enum


def test_CONTROL_the_comparator_refuses_a_doctored_schema():
    path = EXPECT[P + "getAuditGrantRead"][1]
    good = _schema(P + "getAuditGrantRead")
    assert route_mismatches(good, path, _choices()) == []
    import copy
    dropped = copy.deepcopy(good)
    dropped["inputSchema"]["properties"]["read_name"]["enum"].pop()
    assert route_mismatches(dropped, path, _choices())
    renamed = copy.deepcopy(good)
    renamed["inputSchema"]["properties"]["grant"] = renamed["inputSchema"]["properties"].pop("grant_id")
    assert route_mismatches(renamed, path, _choices())
    extra = copy.deepcopy(good)
    extra["inputSchema"]["properties"]["limit"] = {"type": "integer"}
    assert route_mismatches(extra, path, _choices())
    unrequired = copy.deepcopy(good)
    unrequired["inputSchema"]["required"] = ["grant_id"]
    assert route_mismatches(unrequired, path, _choices())


def test_CONTROL_a_read_added_to_the_service_is_a_choice_of_a_schema_built_after_it(monkeypatch):
    patched = {k: dict(v) for k, v in ag.READS.items()}
    patched["developer"]["zzz_new_read"] = next(iter(ag.READS["developer"].values()))
    monkeypatch.setattr(ag, "READS", patched)
    built = [s for s in ta.build_tool_schemas() if s["name"] == P + "getAuditGrantRead"][0]
    assert "zzz_new_read" in built["inputSchema"]["properties"]["read_name"]["enum"]


def test_CONTROL_a_write_is_not_read_only():
    assert not tc.is_read_only({"name": P + "revokeAuditGrant"})
    assert not tc.is_read_only({"name": P + "issueAuditGrant"})


# --- the calls ------------------------------------------------------------------------------------------------------------------------

def _calls(monkeypatch):
    seen: List[dict] = []

    async def fake(auth, method, path, json_body=None, params=None, op_name="", timeout=None):
        seen.append({"method": method, "path": path, "body": json_body, "params": params, "op": op_name})
        return {"ok": True}
    monkeypatch.setattr(ta, "_chat_request", fake)
    return seen


def test_each_tool_calls_its_route_with_the_grant_and_the_read_in_the_path(monkeypatch):
    seen = _calls(monkeypatch)
    asyncio.run(ta.list_audit_grants(AUTH))
    asyncio.run(ta.get_audit_grant(AUTH, "agr_1"))
    asyncio.run(ta.list_audit_grant_reads(AUTH, "agr_1"))
    asyncio.run(ta.get_audit_grant_read(AUTH, "agr_1", "members"))
    assert [(c["method"], c["path"]) for c in seen] == [
        ("GET", "/api/v1/audit-grants"), ("GET", "/api/v1/audit-grants/agr_1"), ("GET", "/api/v1/audit/agr_1"), ("GET", "/api/v1/audit/agr_1/members")]
    assert all(c["body"] is None for c in seen), "a read sends no body"


def test_a_grant_id_or_read_name_is_one_path_segment(monkeypatch):
    seen = _calls(monkeypatch)
    asyncio.run(ta.get_audit_grant_read(AUTH, "a/../b?x=1", "me#mbers"))
    assert seen[0]["path"] == "/api/v1/audit/a%2F..%2Fb%3Fx%3D1/me%23mbers", seen[0]["path"]


@pytest.mark.parametrize("call", [
    lambda: ta.get_audit_grant(AUTH, ""), lambda: ta.get_audit_grant(AUTH, "  "), lambda: ta.list_audit_grant_reads(AUTH, ""),
    lambda: ta.get_audit_grant_read(AUTH, "", "members"), lambda: ta.get_audit_grant_read(AUTH, "agr_1", ""),
])
def test_every_read_of_data_is_under_a_grant_a_blank_id_or_read_is_refused_before_any_call(monkeypatch, call):
    seen = _calls(monkeypatch)
    out = asyncio.run(call())
    assert "error" in out and seen == [], (out, seen)


def test_the_grant_id_is_required_by_every_tool_that_reads_data():
    for n in TOOLS - {P + "listAuditGrants"}:
        assert "grant_id" in _schema(n)["inputSchema"]["required"], n


def test_a_tool_called_without_a_credential_is_refused_by_the_shared_request_helper():
    """The shared helper refuses an anonymous caller before any request (its own check): the four add no second path."""
    out = asyncio.run(ta.list_audit_grants(SimpleNamespace(auth_type="anonymous", raw_token=None)))
    assert "error" in out and "authentication" in out["error"].lower()
