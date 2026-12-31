"""V0669 T9 (order gwo_810d31c5; design DESIGN_2026-11-20_B_ORG_COMMISSIONING.md, O5): the organization's AGENT door in MCP.

C1 gave an organization's agent holding `guild.post_for_org` seven routes (routers/org_commission.py: post, award, room, verify, cancel, dispute-payout, held-payout)
and no MCP tool, so a session could only reach them with a raw HTTP client. One tool per route: guildOrgPost, guildOrgAward, guildOrgSetRoom, guildOrgVerify,
guildOrgCancel, guildOrgDisputePayout, guildOrgEndHeldPayout. V0691 91-CH adds two of each: asking for changes and giving more time.
Pinned, as V0659 (n) pinned the Guild post:
  * none of the names was taken (TOOL_DISPATCH, the admin table, the aliases), each in exactly one bucket (`guild`), agent tier in the three places (dispatch, tier set,
    audit set), behaviour annotations (none read-only; the cancel and the held-payout ending destructive);
  * each tool's parameters are the route model's fields and its advertised schema the model's documented ones, plus the path ids (and the key the post
    requires), with the model's bounds;
  * each tool sends the route's own request: path, body, and for the post the Idempotency-Key header the route REQUIRES; the route's own model takes what the tool sends;
  * a missing id or key is refused by the tool before any request, an agent token is required.
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

from agentvault_registry.mcp import audit, server, server_admin, tool_categories as tc, tool_metadata, tools_guild as G
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.mcp.tool_aliases import TOOL_ALIASES
from agentvault_registry.routers import org_commission as oc
from agentvault_registry.routers import organizations as orgs
from agentvault_registry.services import work_steps

NAMES = ["guildOrgPost", "guildOrgAward", "guildOrgSetRoom", "guildOrgVerify", "guildOrgCancel", "guildOrgDisputePayout", "guildOrgEndHeldPayout",
         "guildOrgAskChanges", "guildOrgMoreTime"]      # V0691 91-CH
WIRE = ["theprotocol_" + n for n in NAMES]
ORG, OID = "11111111-2222-3333-4444-555555555555", "gwo_0123456789abcdef01234567"


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def auth():
    return MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:eu.test:agent-1", agent_id=1, raw_token="jwt-of-agent-1")


def schema(name):
    return next(s for s in server.ALL_TOOL_SCHEMAS if s["name"] == name)["inputSchema"]


def test_the_names_were_free_and_are_wired_in_every_place_once():
    for w in WIRE:
        assert w not in TOOL_ALIASES and w not in server_admin.ADMIN_TOOL_DISPATCH, w
        assert [s["name"] for s in server.ALL_TOOL_SCHEMAS].count(w) == 1, w
        assert w in server.TOOL_DISPATCH and w in server.TIER2_TOOLS and w in server.AUTH_REQUIRED_TOOLS and w not in server.TIER3_TOOLS, w
        assert w in audit._TIER_2_TOOLS, w
        assert tc.PUBLIC_TOOL_CATEGORIES[w[len("theprotocol_"):]] == "guild", w


def test_none_is_read_only_and_the_cancel_and_the_held_payout_ending_are_destructive():
    for n in NAMES:
        a = tool_metadata.derive_annotations(n)
        assert a["readOnlyHint"] is False, n
        assert a["destructiveHint"] is (n in ("guildOrgCancel", "guildOrgEndHeldPayout")), n


MODELS = {
    "guildOrgPost": oc.OrgAgentOrderCreate, "guildOrgAward": orgs.OrgWorkAwardIn, "guildOrgSetRoom": oc.OrgOrderRoomIn,
    "guildOrgVerify": orgs.OrgWorkVerifyIn, "guildOrgCancel": oc.OrgOrderCancelIn, "guildOrgEndHeldPayout": oc.OrgHeldPayoutIn,
    "guildOrgAskChanges": work_steps.ChangesIn, "guildOrgMoreTime": work_steps.UntilIn,
}
EXTRA = {"guildOrgPost": {"org_id", "idempotency_key"}, "guildOrgDisputePayout": {"org_id", "order_id"}}
PATH_IDS = {"org_id", "order_id"}


@pytest.mark.parametrize("name", NAMES)
def test_each_tools_parameters_and_schema_are_its_routes_model_plus_the_path_ids(name):
    model = set(MODELS[name].model_fields) if name in MODELS else set()
    ids = {"guildOrgPost": {"org_id", "idempotency_key"}}.get(name, PATH_IDS)
    fn = getattr(G, {"guildOrgPost": "guild_org_post", "guildOrgAward": "guild_org_award", "guildOrgSetRoom": "guild_org_set_room",
                     "guildOrgVerify": "guild_org_verify", "guildOrgCancel": "guild_org_cancel", "guildOrgDisputePayout": "guild_org_dispute_payout",
                     "guildOrgEndHeldPayout": "guild_org_end_held_payout", "guildOrgAskChanges": "guild_org_ask_changes",
                     "guildOrgMoreTime": "guild_org_more_time"}[name])
    params = set(inspect.signature(fn).parameters) - {"auth"}
    assert params == model | ids, (name, sorted(params ^ (model | ids)))
    # the advertised schema is the route model's DOCUMENTED members (V0677 77-A10: a member that exists only where its switch serves it, such
    # as OrgAgentOrderCreate.test, is left out of the route's schema and of the tool's while the switch is off; the tool still sends it)
    documented = set((MODELS[name].model_json_schema().get("properties") or {})) if name in MODELS else set()
    props = set(schema("theprotocol_" + name)["properties"]) - {"agent_jwt"}
    assert props == documented | ids, (name, sorted(props ^ (documented | ids)))
    required = set(schema("theprotocol_" + name).get("required") or [])
    assert ids <= required, (name, required)


def test_the_schemas_state_the_models_bounds():
    post = schema("theprotocol_guildOrgPost")["properties"]
    assert post["title"]["maxLength"] == 200 and post["spec"]["maxLength"] == 8000 and post["room_id"]["maxLength"] == 36
    assert post["deadline_seconds"]["minimum"] == 60 and post["deadline_seconds"]["maximum"] == 2592000
    ver = schema("theprotocol_guildOrgVerify")["properties"]
    assert ver["stars"]["minimum"] == 1 and ver["stars"]["maximum"] == 5 and ver["feedback"]["maxLength"] == 2000
    assert schema("theprotocol_guildOrgEndHeldPayout")["properties"]["ending"]["enum"] == ["replay", "return"]
    assert schema("theprotocol_guildOrgCancel")["properties"]["reason"]["maxLength"] == 500
    assert schema("theprotocol_guildOrgSetRoom")["properties"]["room_id"]["maxLength"] == 36


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def _post(path, payload, token, headers=None):
        calls.append((path, payload, token, headers or {}))
        return {"ok": True}
    monkeypatch.setattr(G, "_guild_post_with", _post, raising=False)
    monkeypatch.setattr(G, "_guild_post", lambda path, payload, token: _post(path, payload, token), raising=False)
    return calls


def test_the_post_sends_the_routes_own_request_with_the_idempotency_key_it_requires(sent):
    out = run(G.guild_org_post(auth(), org_id=ORG, idempotency_key="k-1", title="Ship it", bounty="6", spec="what done is", currency="ECU",
                               required_skills=["python"], min_reputation="10", deadline_seconds=3600, stake_required="1",
                               intended_worker_did="did:theprotocol:eu.test:w", room_id=" room-1 "))
    assert out == {"ok": True}
    path, payload, token, headers = sent[-1]
    assert path == f"/api/v1/org-orders/{ORG}" and token == "jwt-of-agent-1" and headers == {"Idempotency-Key": "k-1"}
    body = oc.OrgAgentOrderCreate(**payload)                      # the route's own model takes what the tool sends
    assert body.room_id == "room-1" and body.bounty == "6" and body.title == "Ship it" and body.required_skills == ["python"]


def test_the_other_tools_send_their_routes_request(sent):
    run(G.guild_org_award(auth(), org_id=ORG, order_id=OID, bid_id=7))
    run(G.guild_org_set_room(auth(), org_id=ORG, order_id=OID, room_id="room-9"))
    run(G.guild_org_verify(auth(), org_id=ORG, order_id=OID, accept=False, stars=2, feedback="no"))
    run(G.guild_org_cancel(auth(), org_id=ORG, order_id=OID, reason="scope changed"))
    run(G.guild_org_dispute_payout(auth(), org_id=ORG, order_id=OID))
    run(G.guild_org_end_held_payout(auth(), org_id=ORG, order_id=OID, ending="replay"))
    got = [(p, pl) for p, pl, _t, _h in sent]
    base = f"/api/v1/org-orders/{ORG}/{OID}"
    assert got == [(base + "/award", {"bid_id": 7}), (base + "/room", {"room_id": "room-9"}), (base + "/verify", {"accept": False, "stars": 2, "feedback": "no"}),
                   (base + "/cancel", {"reason": "scope changed"}), (base + "/dispute-payout", {}), (base + "/held-payout", {"ending": "replay"})]
    assert orgs.OrgWorkAwardIn(**got[0][1]) and orgs.OrgWorkVerifyIn(**got[2][1]) and oc.OrgHeldPayoutIn(**got[5][1]) and oc.OrgOrderCancelIn(**got[3][1])
    del sent[:]
    until = "2027-01-05T18:00:00Z"
    run(G.guild_org_ask_changes(auth(), org_id=ORG, order_id=OID, words="Name the sources.", until=until, delivery=2))
    run(G.guild_org_more_time(auth(), org_id=ORG, order_id=OID, until=until))
    got = [(p, pl) for p, pl, _t, _h in sent]
    assert got == [(base + "/changes", {"words": "Name the sources.", "until": until, "delivery": 2}), (base + "/more-time", {"until": until})]
    assert work_steps.ChangesIn(**got[0][1]).delivery == 2 and work_steps.UntilIn(**got[1][1])


def test_an_agent_that_has_looked_at_the_workers_account_says_so(sent):
    """V0687 87-SP2: `checked` is sent only when it is said."""
    run(G.guild_org_end_held_payout(auth(), org_id=ORG, order_id=OID, ending="return", checked=True))
    assert sent[-1][1] == {"ending": "return", "checked": True} and oc.OrgHeldPayoutIn(**sent[-1][1]).checked is True
    assert oc.OrgHeldPayoutIn(ending="return").checked is False


def test_a_missing_id_or_key_is_refused_before_any_request_and_an_agent_token_is_required(sent):
    assert "error" in run(G.guild_org_post(auth(), org_id=ORG, idempotency_key="", title="t", bounty="6"))
    assert "error" in run(G.guild_org_post(auth(), org_id="", idempotency_key="k", title="t", bounty="6"))
    assert "error" in run(G.guild_org_award(auth(), org_id=ORG, order_id="", bid_id=1))
    assert "error" in run(G.guild_org_end_held_payout(auth(), org_id=ORG, order_id=OID, ending="burn"))
    assert sent == []
    anon = MCPAuthContext(auth_type="none", agent_did=None, agent_id=None, raw_token=None)
    with pytest.raises(Exception):
        run(G.guild_org_cancel(anon, org_id=ORG, order_id=OID))


def test_the_ids_in_the_path_are_encoded_not_concatenated(sent):
    run(G.guild_org_cancel(auth(), org_id=ORG, order_id="gwo_x/../../admin"))
    assert sent[-1][0] == f"/api/v1/org-orders/{ORG}/gwo_x%2F..%2F..%2Fadmin/cancel"


# ── session-code's review of T9 (REVIEWS_2026-11-20_BATCH_B.md, findings 2 and 3) ──────────────────────────────────────────

ORDER_BOUND = [
    (G.guild_org_award, {"bid_id": 1}), (G.guild_org_set_room, {"room_id": "r"}), (G.guild_org_verify, {}), (G.guild_org_cancel, {}),
    (G.guild_org_dispute_payout, {}), (G.guild_org_end_held_payout, {"ending": "replay"}),
]


@pytest.mark.parametrize("fn,extra", ORDER_BOUND, ids=[f.__name__ for f, _ in ORDER_BOUND])
@pytest.mark.parametrize("missing", [None, "", "  "])
def test_a_missing_order_id_is_refused_and_never_becomes_the_post_path(sent, fn, extra, missing):
    """RED before: a null order_id made the path the post's (/api/v1/org-orders/{org}), so award, room, verify, cancel, dispute-payout and held-payout POSTed there."""
    out = run(fn(auth(), org_id=ORG, order_id=missing, **extra))
    assert "error" in out and "order_id" in out["error"]
    assert sent == []


def test_the_posts_own_path_is_still_the_post_path(sent):
    assert G._org_path(ORG) == f"/api/v1/org-orders/{ORG}"
    assert G._org_path(ORG, OID, "/award") == f"/api/v1/org-orders/{ORG}/{OID}/award"
    assert G._org_path(ORG, None, "/award") is None and G._org_path(ORG, "", "/award") is None


def test_deadline_seconds_has_no_default_under_its_own_minimum():
    prop = schema("theprotocol_guildOrgPost")["properties"]["deadline_seconds"]
    assert "default" not in prop or prop["default"] >= prop["minimum"], "a default of 0 sits under the minimum of 60"


def test_stake_required_states_the_models_floor_and_a_negative_is_refused_before_any_request(sent):
    """The model has ge=0. The argument is a decimal string, so the floor is a pattern: zero or more, or empty."""
    import re
    prop = schema("theprotocol_guildOrgPost")["properties"]["stake_required"]
    pat = re.compile(prop["pattern"])
    for good in ("", "0", "2.5", "100"):
        assert pat.fullmatch(good), good
    for bad in ("-1", "-0.5", "abc", "1e3x"):
        assert not pat.fullmatch(bad), bad
    out = run(G.guild_org_post(auth(), org_id=ORG, idempotency_key="k", title="t", bounty="6", stake_required="-1"))
    assert "error" in out and "stake_required" in out["error"]
    assert sent == []
    run(G.guild_org_post(auth(), org_id=ORG, idempotency_key="k", title="t", bounty="6", stake_required="0"))
    assert sent and sent[0][1]["stake_required"] == 0.0
