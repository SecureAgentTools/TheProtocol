"""V0669 T7 (order gwo_7a300947; design DESIGN_2026-11-20_B2_MCP_TOOLSETS.md orders B2-a and B2-c): the MCP buckets, named for today's families.

The buckets were cut on 2026-07-14 and never re-cut: two catch-alls (dev-lifecycle 117, account 91), OurChat's 22 tools in `account` and `guild`, the 25 organization tools in
`dev-lifecycle` and `discovery`, workflow templates in `discovery` and `payments-a2a`, quantum in `discovery`, fiat listed where its switch is off. A small model asked to "use the
chat" had to load account management to find it. Categories drive LISTING ONLY (tool_categories.py's own rule): nothing here changes a tool's behaviour or authorization, and an old
bucket name still selects what it held.

Pinned: each family's tools by NAME PATTERN in its bucket (a chat tool added to `account` fails), the catch-alls gone, every old bucket name still accepted and expanding to its
families, the four presets, ?profile=, and fiat listed only where FIAT_ONRAMP_ENABLED is on. The existing tests/test_mcp_every_tool_in_a_bucket.py (every listed tool in exactly one
primary bucket) still holds.
"""
from __future__ import annotations

import re

import pytest

from agentvault_registry.mcp import server
from agentvault_registry.mcp import tool_categories as tc
from agentvault_registry.mcp import tool_switches as sw

FAMILIES = [       # ORDERED: the first matching family owns a name (listOrganizationCodeDistributions is code governance, not organizations)
    ("code-governance", r"(CodeChange|CodeDistribution|ContributorTrack|^equipTitle$)"),
    ("chat", r"(Chat|Conversation|^readThread$|SupportReview|OrderRoom)"),
    ("organizations", r"(Organization|OrgInvitation|OrgTrackRecord|OrgPublicFeed|AgentToOrg|AgentFromOrg|TeamMember|^getMyOrganizations$|^acceptOrgInvitation$)"),
    ("workflows", r"WorkflowTemplate"),
    ("quantum", r"Quantum"),
    ("webhooks", r"Webhook"),
    ("locks-bonds", r"ReputationBond"),
]
OLD_CATCH_ALLS = {"dev-lifecycle", "account"}


def _names():
    return sorted(tc.bare_name(s["name"]) for s in server.ALL_TOOL_SCHEMAS)


def _owner(name):
    for bucket, pattern in FAMILIES:
        if re.search(pattern, name):
            return bucket
    return None


@pytest.mark.parametrize("bucket,pattern", FAMILIES)
def test_every_tool_of_a_family_is_in_its_bucket_by_name_pattern(bucket, pattern):
    """RED on the 2026-07-14 map: OurChat in `account`, organizations in `dev-lifecycle`, quantum in `discovery`, workflow templates split."""
    names = [n for n in _names() if _owner(n) == bucket]
    assert names, f"the pattern for {bucket} matched nothing (a probe that saw nothing)"
    wrong = {n: tc.PUBLIC_TOOL_CATEGORIES[n] for n in names if tc.PUBLIC_TOOL_CATEGORIES[n] != bucket}
    assert not wrong, f"{bucket}: {wrong}"


def test_chat_is_one_bucket_and_the_chat_tools_the_design_names_are_in_it():
    chat = {n for n in _names() if tc.PUBLIC_TOOL_CATEGORIES[n] == "chat"}
    # about two dozen at V0669; V0690 90-RT added the six room tools. The bound is the one every bucket has (below)
    assert 20 <= len(chat) <= 45, len(chat)
    assert {"sendChatMessage", "listConversations", "readThread", "syncChat", "guildSetOrderRoom"} <= chat


def test_the_two_catch_alls_are_gone_as_buckets_and_the_families_that_replace_them_exist():
    assert not (OLD_CATCH_ALLS & set(tc.PUBLIC_BUCKETS))
    for b in ("chat", "organizations", "workflows", "quantum", "code-governance", "webhooks", "contracts", "disputes", "cicd-bundles", "agents", "account-security",
              "notifications-support", "flares-achievements", "identity-keys", "zkp-attestations", "reputation-trust", "operators-frames", "locks-bonds"):
        assert b in tc.PUBLIC_BUCKETS, b
    sizes = {}
    for b in tc.PUBLIC_TOOL_CATEGORIES.values():
        sizes[b] = sizes.get(b, 0) + 1
    assert max(v for k, v in sizes.items() if k != "core") <= 45, sizes          # no bucket is a catch-all any more (117 and 91 before)


def test_every_tool_is_in_exactly_one_primary_bucket_and_that_bucket_exists():
    assert len(_names()) > 400
    for n in _names():
        assert tc.PUBLIC_TOOL_CATEGORIES[n] in tc.PUBLIC_BUCKETS, n


def test_an_old_bucket_name_still_selects_what_it_held_through_its_new_families():
    """A client that asks for ?toolsets=account or dev-lifecycle (or staking-rewards, identity) keeps its tools: the old name expands to the buckets they went to."""
    sel, unknown = tc.parse_toolsets("account,dev-lifecycle,staking-rewards,identity")
    assert unknown == []
    assert {"chat", "account-security", "locks-bonds", "agents", "identity-keys", "core"} <= sel
    assert "guild" not in sel


def test_a_truly_unknown_bucket_is_still_reported_and_the_rest_served():
    sel, unknown = tc.parse_toolsets("chat,nonsense")
    assert unknown == ["nonsense"] and "chat" in sel


def test_the_chat_bucket_lists_the_chat_tools_with_core_and_nothing_of_account_management():
    names = {s["name"] for s in tc.filter_schemas(server.ALL_TOOL_SCHEMAS, {"chat", "core"})}
    assert "theprotocol_sendChatMessage" in names and "theprotocol_getAgentToken" in names
    assert "theprotocol_authRegister" not in names and "theprotocol_createApiKey" not in names


@pytest.mark.parametrize("preset", ["guild-worker", "code-session", "market-trader", "scout-readonly"])
def test_each_preset_is_a_selectable_overlay_over_existing_tools(preset):
    assert preset in tc.PUBLIC_OVERLAY_BUCKETS and "pocket" in tc.PUBLIC_OVERLAY_BUCKETS
    members = tc.PUBLIC_OVERLAY_BUCKETS[preset][1]
    assert len(members) >= 15 and all(m in tc.PUBLIC_TOOL_CATEGORIES for m in members)
    sel, unknown = tc.parse_toolsets(preset)
    assert unknown == [] and preset in sel


def test_the_guild_worker_preset_is_core_plus_chat_plus_guild_plus_the_a2a_payment_lifecycle():
    names = {n for n in tc.PUBLIC_OVERLAY_BUCKETS["guild-worker"][1]}
    cats = {tc.PUBLIC_TOOL_CATEGORIES[n] for n in names}
    assert cats == {"chat", "guild", "payments-a2a"}, cats                 # core is implicit in every selection
    assert {"guildBid", "guildSubmitWork", "sendChatMessage", "authorizePayment"} <= names
    assert len(names) < 90, len(names)                                      # a worker loads dozens of tools, not 456


SCOUT_ABSENT = ("getPublicShowcaseCall", "transferUnits", "smartSend", "invokeTool", "enableToolset", "disableToolset")


def test_the_scout_preset_lists_only_tools_that_read_judged_by_their_annotation_not_their_name():
    """session-code's review: scout-readonly listed getPublicShowcaseCall (it settles a payment from the showcase payer) and, with core, transferUnits, smartSend and
    invokeTool. A read-only profile is judged by each tool's readOnlyHint, with two named overrides (the four Guild reads lack the hint; the showcase call has it wrongly)."""
    sel, unknown = tc.parse_toolsets("scout-readonly")
    assert unknown == []
    listed = tc.filter_schemas(server.ALL_TOOL_SCHEMAS, sel)
    assert len(listed) > 50, len(listed)
    bad = [x["name"] for x in listed if not tc.is_read_only(x)]
    assert not bad, bad
    names = {x["name"] for x in listed}
    for n in SCOUT_ABSENT:
        assert "theprotocol_" + n not in names, n
    for n in ("guildListOrders", "guildGetOrder", "guildMyWork", "guildNetworkBoard", "getAgentToken", "getMyBalance", "discoverAgents"):
        assert "theprotocol_" + n in names, n
    assert not [x["name"] for x in listed if not (x.get("annotations") or {}).get("readOnlyHint") and tc.bare_name(x["name"]) not in tc.READ_ONLY_OVERRIDES]


def test_the_showcase_call_is_not_read_only_whatever_its_name_says():
    assert not tc.is_read_only({"name": "theprotocol_getPublicShowcaseCall", "annotations": {"readOnlyHint": True}})
    assert tc.is_read_only({"name": "theprotocol_guildGetOrder", "annotations": {"readOnlyHint": False}})
    assert tc.is_read_only({"name": "theprotocol_getMyBalance", "annotations": {"readOnlyHint": True}})
    assert not tc.is_read_only({"name": "theprotocol_transferUnits", "annotations": {"readOnlyHint": False}})


def test_the_other_presets_still_carry_core_and_the_scout_cut_applies_only_to_a_read_only_preset():
    sel, _ = tc.parse_toolsets("guild-worker")
    names = {x["name"] for x in tc.filter_schemas(server.ALL_TOOL_SCHEMAS, sel)}
    assert "theprotocol_transferUnits" in names and "theprotocol_guildBid" in names


def test_the_code_session_preset_has_the_code_governance_tools():
    names = tc.PUBLIC_OVERLAY_BUCKETS["code-session"][1]
    assert {"getCodeDistribution", "proposeCodeDistributionChange", "voteCodeDistributionChange"} <= names


def test_profile_in_the_query_selects_a_preset_like_toolsets():
    class Req:
        query_params = {"profile": "guild-worker"}
        headers = {}
    mode, selected, problems = server._resolve_tool_visibility(Req())
    assert selected is not None and "guild-worker" in selected and problems == []
    names = {s["name"] for s in tc.filter_schemas(server.ALL_TOOL_SCHEMAS, selected)}
    assert "theprotocol_guildBid" in names and "theprotocol_getAgentToken" in names and len(names) < 100, len(names)


def test_an_unknown_profile_is_refused_like_an_unknown_bucket():
    """The code answers -32602 naming the valid presets (problems become the refusal in tools/list), the same as an unknown ?toolsets= name; the first draft's test name
    and the docs said 'warned'."""
    class Req:
        query_params = {"profile": "nonsense"}
        headers = {}
    mode, selected, problems = server._resolve_tool_visibility(Req())
    assert any("nonsense" in p and "guild-worker" in p for p in problems), problems


# --- the review's other points ------------------------------------------------------------------------------------------------------------

def test_the_reputation_bond_tools_are_in_locks_bonds_with_their_family_test():
    for n in ("depositReputationBond", "unlockReputationBond", "getMyReputationBondStatus"):
        assert tc.PUBLIC_TOOL_CATEGORIES[n] == "locks-bonds", n


def test_oauth_token_exchange_and_the_operator_bundle_are_filed_where_they_belong():
    assert tc.PUBLIC_TOOL_CATEGORIES["oauthTokenExchange"] == "account-security"
    assert tc.PUBLIC_TOOL_CATEGORIES["getOperatorMyBundle"] == "operators-frames"


def test_a_stored_legacy_selection_expands_when_it_is_listed():
    """A selection stored before the roll ('account') is read raw by the gateway and filter_schemas: it listed core only."""
    names = {x["name"] for x in tc.filter_schemas(server.ALL_TOOL_SCHEMAS, {"account", "core"})}
    assert "theprotocol_sendChatMessage" in names and "theprotocol_getMyApiKeys" in names, len(names)
    assert {x["name"] for x in tc.filter_schemas(server.ALL_TOOL_SCHEMAS, {"dev-lifecycle", "core"})} >= {"theprotocol_createAgent", "theprotocol_createVersion"}


async def test_the_gateway_accepts_the_old_names_and_reads_a_stored_one_expanded():
    from agentvault_registry.mcp import tools_gateway as gw
    r = await gw.modify_session_toolsets("ctx-legacy", ["account", "dev-lifecycle"], is_admin=False, enable=True)
    assert "error" not in r, r
    assert {"chat", "account-security", "agents", "cicd-bundles"} <= set(r["enabled_toolsets"]), r
    r2 = await gw.modify_session_toolsets("ctx-legacy", ["account"], is_admin=False, enable=False)
    assert "chat" not in r2["enabled_toolsets"] and "agents" in r2["enabled_toolsets"], r2
    assert "profile" in r["note"].lower()
    gw._local_sessions[gw._session_key("ctx-stored", False)] = {"account"}                  # written before the roll
    got = await gw.get_session_selection("ctx-stored", is_admin=False)
    assert got and {"chat", "account-security", "core"} <= got and "account" not in got, got
    await gw.modify_session_toolsets("ctx-legacy", [], is_admin=False, enable=False)


async def test_search_tools_finds_inside_a_preset():
    from agentvault_registry.mcp import tools_gateway as gw
    r = await gw.search_tools(server.ALL_TOOL_SCHEMAS, is_admin=False, query="bid", toolsets="guild-worker")
    assert "error" not in r and any(x["name"].endswith("guildBid") for x in r["results"]), r
    r = await gw.search_tools(server.ALL_TOOL_SCHEMAS, is_admin=False, query="transfer", toolsets="scout-readonly")
    assert not any(x["name"].endswith(("transferUnits", "smartSend")) for x in r["results"]), r


async def test_initialize_names_no_fiat_tool_where_the_on_ramp_is_off(monkeypatch):
    monkeypatch.delenv("FIAT_ONRAMP_ENABLED", raising=False)
    off = (await server._handle_initialize({}))["instructions"]
    assert "getFiatTiers" not in off and "getFiatProviders" not in off and "getFiatQuote" not in off
    monkeypatch.setenv("FIAT_ONRAMP_ENABLED", "true")
    on = (await server._handle_initialize({}))["instructions"]
    assert "getFiatTiers" in on and "getFiatQuote" in on


def test_the_fiat_switch_has_one_helper_and_the_router_and_the_listing_read_it():
    import inspect
    from agentvault_registry.core import fiat_switch
    from agentvault_registry.routers import fiat_onramp
    assert fiat_switch.fiat_onramp_enabled.__name__ == "fiat_onramp_enabled"
    assert "fiat_switch" in inspect.getsource(fiat_onramp._fiat_enabled)
    assert "fiat_switch" in inspect.getsource(sw.listed)
    assert not hasattr(sw, "_fiat_enabled")


def test_the_consoles_own_connect_url_still_lists_what_it_listed_before():
    """frameHost.ts's ?toolsets=wallet,discovery listed 98 tools before the re-cut and 79 after: the wallet and discovery tools of the 2026-07-14 map now live in these
    families too, so the URL names them all."""
    import pathlib
    src = (pathlib.Path(tc.__file__).resolve().parents[1] / "static/new_registry_frontend/src/services/frameHost.ts")
    if not src.is_file():
        pytest.skip("the console source is not in this image")
    m = re.search(r"\?toolsets=([a-z,-]+)`", src.read_text(encoding="utf-8"))
    assert m, "the connect URL's toolsets"
    got = set(m.group(1).split(","))
    assert {"wallet", "discovery", "identity-keys", "operators-frames", "organizations", "quantum", "workflows"} <= got, got
    sel, unknown = tc.parse_toolsets(m.group(1))
    assert unknown == []
    assert len(tc.filter_schemas(server.ALL_TOOL_SCHEMAS, sel)) >= 98


# --- fiat: listed only where the switch is on -----------------------------------------------------------------------------------------

FIAT_TOOLS = ["getFiatTiers", "getFiatProviders", "getFiatQuote", "getFiatPurchaseSession", "getMyFiatPurchases", "getFiatStatsPublic"]


def test_fiat_tools_are_listed_only_where_fiat_onramp_is_on(monkeypatch):
    """RED before: the six fiat tools were listed on the public network, where the on-ramp is off and answers 503."""
    for n in FIAT_TOOLS:
        assert tc.PUBLIC_TOOL_CATEGORIES[n] == "fiat"
    monkeypatch.delenv("FIAT_ONRAMP_ENABLED", raising=False)
    assert not any(sw.listed("theprotocol_" + n) for n in FIAT_TOOLS)
    monkeypatch.setenv("FIAT_ONRAMP_ENABLED", "true")
    assert all(sw.listed("theprotocol_" + n) for n in FIAT_TOOLS)
    monkeypatch.setenv("FIAT_ONRAMP_ENABLED", "false")
    assert not any(sw.listed("theprotocol_" + n) for n in FIAT_TOOLS)


def test_an_unlisted_fiat_tool_still_executes_by_name(monkeypatch):
    """Listing is what a client is told, never what it may try: the route refuses with its own sentence. Nothing in the
    switches refuses a tool by name (the games' switch was the only one that did, and left in V0674), so an unlisted
    fiat tool is still in the dispatch table."""
    from agentvault_registry.mcp import server
    monkeypatch.delenv("FIAT_ONRAMP_ENABLED", raising=False)
    assert not sw.listed("theprotocol_getFiatTiers")
    assert "theprotocol_getFiatTiers" in server.TOOL_DISPATCH and not hasattr(sw, "dispatchable")


def test_the_other_tools_are_unaffected_by_the_fiat_switch(monkeypatch):
    monkeypatch.delenv("FIAT_ONRAMP_ENABLED", raising=False)
    assert sw.listed("theprotocol_getMyBalance") and sw.listed("theprotocol_guildBid")


# --- session-code's second review ------------------------------------------------------------------------------------------------------------

def test_a_read_only_preset_makes_the_whole_selection_read_only_in_any_combination():
    """scout-readonly cuts the WHOLE selection to the tools that read (the safe reading): chat plus scout lists no sendChatMessage, guild-worker plus scout drops
    authorizePayment, a bucket named beside it loses its writes too."""
    for combo, absent, present in (
        ("chat,scout-readonly", "sendChatMessage", "listConversations"),     # readThread is not annotated read-only: its join=true option joins a room
        ("guild-worker,scout-readonly", "authorizePayment", "guildGetOrder"),
        ("wallet,scout-readonly", "transferUnits", "getMyBalance"),
    ):
        sel, unknown = tc.parse_toolsets(combo)
        assert unknown == [], combo
        names = {x["name"] for x in tc.filter_schemas(server.ALL_TOOL_SCHEMAS, sel)}
        assert "theprotocol_" + absent not in names, (combo, absent)
        assert "theprotocol_" + present in names, (combo, present)
        assert all(tc.is_read_only(x) for x in tc.filter_schemas(server.ALL_TOOL_SCHEMAS, sel)), combo


def test_the_landing_pages_bucket_count_is_the_real_one():
    """The landing card's bucket count is not typed in the page: the console's build reads it from this module's PUBLIC_BUCKETS into
    src/data/landingAtlas.generated.json (`docs.mcpBuckets`), and the page binds that number. Counted here with the module itself, a second road to the same fact."""
    import json
    import pathlib
    fe = pathlib.Path(tc.__file__).resolve().parents[1] / "static/new_registry_frontend"
    src, data = fe / "src/views/LandingPage.vue", fe / "src/data/landingAtlas.generated.json"
    if not src.is_file() or not data.is_file():
        pytest.skip("the console source is not in this image")
    docs = json.loads(data.read_text(encoding="utf-8"))["docs"]
    assert docs["mcpBuckets"] == len(tc.PUBLIC_BUCKETS), (docs["mcpBuckets"], len(tc.PUBLIC_BUCKETS))
    page = src.read_text(encoding="utf-8")
    assert re.search(r"mcpc-endpoint-count\">\{\{ mcpN\.buckets \}\} buckets<", page), "the landing card binds the bucket count"
    assert not re.search(r"mcpc-endpoint-count\">\d+ buckets<", page), "the landing card does not type it"


def test_no_module_reads_the_fiat_env_var_itself_but_the_one_helper():
    """The switch has ONE reader (core/fiat_switch.py): the router, the MCP listing, the registry-config view and the provider registry ask it."""
    import pathlib
    root = pathlib.Path(tc.__file__).resolve().parents[1]
    readers = sorted(str(p.relative_to(root)) for p in root.rglob("*.py")
                     if 'getenv("FIAT_ONRAMP_ENABLED"' in p.read_text(encoding="utf-8") or "get(\"FIAT_ONRAMP_ENABLED\"" in p.read_text(encoding="utf-8"))
    assert readers == ["core/fiat_switch.py"], readers
