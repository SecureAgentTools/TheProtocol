"""90-MX: the writing tools that had no row looking at their effect now read it back through another door (or say why none
can), and the census of tools without such a row is empty.

Each read-back runs against a target that stores what the write said, and against targets that answer the write exactly as
well and store something else: green on the first, red (a BUG-FIND on the tool's row) on each of the others. A canary path is
never flipped, and a failed row never quotes a second factor's secret, codes or tokens.
"""
import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_agents as agents
from agentvault_registry.api_tests.contracts import earned_ad_chat_tools as chat_tools
from agentvault_registry.api_tests.contracts import earned_ad_compared_limits as limits
from agentvault_registry.api_tests.contracts import earned_ad_developers as devs
from agentvault_registry.api_tests.contracts import earned_ad_federation as fed
from agentvault_registry.api_tests.contracts import earned_ad_platform as platform
from agentvault_registry.api_tests.contracts import earned_agent_public as public
from agentvault_registry.api_tests.contracts import earned_refusal_slice2 as slice2
from agentvault_registry.api_tests.contracts import effect_rows
from agentvault_registry.api_tests.contracts import mcp_lifecycles as lc

ROW = lambda tool: "admin_effect: " + tool.removeprefix("theprotocol_")


async def answer(value):
    return True, value, "200"


def bug(row):
    return str(row.get("fail_reason") or "").startswith("BUG-FIND")


# ── a federation peer registered and updated, in its owner's own list ──────────────────────────────────────────


SENT = {"name": "MCP fixture partner t1", "base_url": "https://mcp-fixture-t1.theprotocol.test", "description": "first"}


def registrations_run(lie=""):
    row = {"id": 7, "status": "pending_approval", "name": SENT["name"], "base_url": SENT["base_url"] + "/",
           "description": "updated"}
    if lie == "not_listed":
        row["id"] = 8
    if lie == "other_status":
        row["status"] = "ACTIVE"
    if lie == "other_address":
        row["base_url"] = "https://elsewhere.theprotocol.test"
    if lie == "update_lost":
        row["description"] = "first"

    async def rpc(tool, args, jwt=None, timeout=30):
        assert tool == "theprotocol_getMyFederationRegistrations"
        return await answer({"items": [row]})
    outcomes = {t: {"healthy": True, "fail_reason": None, "skip_reason": None}
                for t in ("theprotocol_createFederationPeer", "theprotocol_updateFederationPeer")}
    asyncio.run(fed._registrations_show(rpc, lambda b: b, outcomes, "owner", 7, SENT, "updated"))
    return outcomes


@pytest.mark.parametrize("lie, red_create, red_update", [("", False, False), ("not_listed", True, True),
                                                         ("other_status", True, False), ("other_address", True, False),
                                                         ("update_lost", False, True)])
def test_a_registration_and_its_update_are_in_the_owners_own_list(lie, red_create, red_update):
    outcomes = registrations_run(lie)
    assert bug(outcomes["theprotocol_createFederationPeer"]) is red_create, outcomes
    assert bug(outcomes["theprotocol_updateFederationPeer"]) is red_update, outcomes


# ── a SPIRE orphan of the run's own agent, gone from the agent's own mTLS status ────────────────────────────────


def orphan_run(before, after, deleted=True):
    seen = []

    async def rpc(tool, args, jwt=None, timeout=30):
        assert tool == "theprotocol_getMyMtlsStatus" and jwt == "owner" and args == {"agent_jwt": "agent"}
        seen.append(tool)
        return await answer({"spire_entry_exists": before if len(seen) == 1 else after})

    async def admin(tool, args, jwt=None, timeout=30):
        assert tool == "theprotocol_deleteSpireOrphan" and args == {"spiffe_id": "spiffe://x/agent/1"}
        return await answer({"status": "deleted" if deleted else "not_found"})
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=admin)
    asyncio.run(agents._orphan_removed(rpc, lambda b: b, bag, outcomes, {"agent_jwt": "agent", "owner_jwt": "owner"},
                                       "spiffe://x/agent/1"))
    return outcomes[ROW("theprotocol_deleteSpireOrphan")]


def test_an_orphan_deleted_is_gone_from_the_agents_own_status():
    row = orphan_run(True, False)
    assert row["healthy"] and not row.get("skip_reason"), row


def test_an_orphan_still_there_after_its_delete_is_red():
    assert bug(orphan_run(True, True))


def test_an_entry_never_read_there_is_not_measured_rather_than_green():
    row = orphan_run(None, False)
    assert not row["healthy"] and "NOT MEASURED" in str(row.get("skip_reason") or row.get("fail_reason")), row


# ── the API tester's answer, compared with the public read it ran ───────────────────────────────────────────────


@pytest.mark.parametrize("said, ok", [
    ({"statusCode": 200, "healthy": True, "responseData": {"environment": "sandbox"}}, True),
    ({}, False),                                                            # the old check passed an empty answer
    ({"status_code": 200, "success": True}, False),                         # the old check's fields: the tester never sends them
    ({"statusCode": 500, "healthy": False, "responseData": None}, False),
    ({"statusCode": 200, "healthy": True, "responseData": {"environment": "production"}}, False),
])
def test_the_api_testers_answer_is_the_read_it_ran(said, ok):
    assert (platform._api_tester_said(said, "sandbox") is None) is ok


# ── a canary path is never flipped ──────────────────────────────────────────────────────────────────────────────


def test_the_canary_toggle_is_named_and_meets_only_a_path_that_names_nothing():
    toggled = []

    async def admin(tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        if name == "getCanaryStatus":
            return await answer({"paths": [{"id": 3, "is_active": True}]})
        if name == "toggleCanaryPath":
            toggled.append(args["path_id"])
            return True, {"error": "returned HTTP 404: Canary path not found"}, "404"
        if name == "adminCanaryFleetStatus":
            return await answer({"mode": "follower"})
        if name == "fireCanaryPath":
            return True, {"error": "returned HTTP 409: this registry's canary runner is a follower"}, "409"
        raise AssertionError(tool)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=admin)
    asyncio.run(platform._canary(admin, lambda b: b, bag, outcomes))
    assert toggled == [platform.NO_SUCH_PATH], toggled
    row = outcomes[ROW("theprotocol_toggleCanaryPath")]
    assert not row["healthy"] and "named, not run" in str(row.get("skip_reason") or row.get("fail_reason")), row


# ── a failed row never quotes a second factor's secret, codes or tokens ─────────────────────────────────────────


def test_a_wrongly_accepted_regeneration_is_red_without_its_codes():
    async def rpc(tool, args, jwt=None, timeout=30):
        return await answer({"backup_codes": ["AAAA-1111", "BBBB-2222"], "secret": "JBSWY3DPEHPK3PXP",
                             "access_token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiI1In0.c2lnbmF0dXJlLXZhbHVl",
                             "qr_code": "data:image/png;base64,iVBORw0KGgo"})
    why = asyncio.run(lc._expect_refusal(rpc, lambda b: b, "theprotocol_regenerateBackupCodes", {}, "jwt", codes=(401,),
                                         what="a wrong TOTP code"))
    assert why and "ACCEPTED" in why
    for secret in ("AAAA-1111", "JBSWY3DPEHPK3PXP", "eyJhbGciOiJIUzI1NiJ9", "iVBORw0KGgo"):
        assert secret not in why, why


def test_a_setup_answers_excerpt_keeps_no_qr_image():
    kept = lc.result_excerpt({"status": "setup_required", "qr_code": "data:image/png;base64,iVBORw0KGgo", "secret": "S",
                              "secret_raw": "S", "otpauth_uri": "otpauth://totp/x?secret=S"})
    assert "qr_code" not in kept and "iVBORw0KGgo" not in json.dumps(kept)


# ── a webhook test's own delivery ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("rows, status, ok", [
    ([{"id": "d1", "event_type": "webhook.test", "response_status": 204}], 204, True),
    ([{"id": "d1", "event_type": "webhook.test", "response_status": None}], None, True),   # no sink: a failed delivery is a row
    ([{"id": "d0", "event_type": "webhook.test", "response_status": 204}], 204, False),    # another delivery, not this test's
    ([{"id": "d1", "event_type": "test.ping", "response_status": 204}], 204, False),
    ([{"id": "d1", "event_type": "webhook.test", "response_status": 500}], 204, False),
])
def test_a_webhook_tests_own_delivery_is_in_its_deliveries(rows, status, ok):
    assert (lc._delivery_of("d1", "webhook.test", status)({"deliveries": rows}) is None) is ok


def test_the_newest_epoch_is_read_from_the_status_door():
    async def rpc(tool, args, jwt=None, timeout=30):
        assert tool == "theprotocol_getReputationComputationStatus"
        return await answer({"epoch": rpc.epoch})
    for epoch, want in ((12, (True, 12)), (None, (True, None))):
        rpc.epoch = epoch
        assert asyncio.run(lc._newest_epoch(rpc, lambda b: b, "dev")) == want

    async def gone(tool, args, jwt=None, timeout=30):
        return True, {"error": "returned HTTP 404"}, "404"
    assert asyncio.run(lc._newest_epoch(gone, lambda b: b, "dev")) == (False, None)


# ── a workflow step's order: the workflow, the Guild, the owner's balance and ledger ─────────────────────────────


OWNER, DUST = "did:theprotocol:owner", Decimal(slice2.DUST)


def posted_run(lie=""):
    order = {"status": "open", "poster_did": OWNER, "bounty": slice2.DUST}
    events = [{"event_type": "posted"}]
    held, holds = Decimal("1") - DUST, [{"amount": "-" + slice2.DUST, "attached_message": "guildref:o1:hold"}]
    view = {"status": "running", "steps": [{"key": "a", "order_id": "o1", "attempt": 1}]}
    if lie == "view_names_no_order":
        view["steps"][0]["order_id"] = None
    if lie == "order_not_open":
        order["status"] = "cancelled"
    if lie == "other_bounty":
        order["bounty"] = "0.02"
    if lie == "posted_twice":
        events = events * 2
    if lie == "nothing_held":
        held = Decimal("1")
    if lie == "held_twice":
        held, holds = Decimal("1") - 2 * DUST, holds * 2
    if lie == "ledger_holds_twice":                 # the balance is right, the ledger names the order's hold twice
        holds = holds * 2

    async def rpc(tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        if name == "getWorkflow":
            return await answer(view)
        if name == "guildGetOrder":
            return await answer({"order": order, "events": events})
        if name == "getBatchAgentBalances":
            return await answer({"balances": {OWNER: {"balance": str(held)}}})
        if name == "getMyTegTransactions":
            return await answer({"transactions": holds})
        raise AssertionError(tool)
    outcomes = {slice2.START: {"healthy": True, "fail_reason": None, "skip_reason": None}}
    bag = SimpleNamespace(developer_jwt="dev")
    asyncio.run(slice2._posted_shows(rpc, lambda b: b, bag, outcomes, slice2.START, "wf_1", "agent", "o1", OWNER, Decimal("1"),
                                     lambda v: slice2._posted_problem(v, "a", "o1", 1)))
    return outcomes[slice2.START]


@pytest.mark.parametrize("lie, ok", [("", True), ("view_names_no_order", False), ("order_not_open", False),
                                     ("other_bounty", False), ("posted_twice", False), ("nothing_held", False),
                                     ("held_twice", False), ("ledger_holds_twice", False)])
def test_a_step_posted_is_an_open_order_held_once(lie, ok):
    row = posted_run(lie)
    assert row["healthy"] is ok, row
    assert ok or bug(row)


# ── a bid, a submission, a forge run, a change into a line, an agent's flare, a progress card, a listing ────────


@pytest.mark.parametrize("bids, ok", [([{"bidder_did": "w", "price": "0.01"}], True), ([], False),
                                      ([{"bidder_did": "w", "price": "0.01"}] * 2, False),
                                      ([{"bidder_did": "w", "price": "0.02"}], False)])
def test_the_bid_is_on_the_order_once_at_its_price(bids, ok):
    assert (public._bid_problem({"bids": bids}, "w") is None) is ok


@pytest.mark.parametrize("order, events, ok", [({"status": "submitted", "worker_did": "w"}, ["submitted"], True),
                                               ({"status": "awarded", "worker_did": "w"}, ["submitted"], False),
                                               ({"status": "submitted", "worker_did": "x"}, ["submitted"], False),
                                               ({"status": "submitted", "worker_did": "w"}, [], False)])
def test_the_work_submitted_is_on_the_order(order, events, ok):
    got = {"order": order, "events": [{"event_type": e} for e in events]}
    assert (public._submitted_problem(got, "w") is None) is ok


@pytest.mark.parametrize("st, mine, ok", [(200, [{"run_id": "r", "suite": "k"}], True), (404, [], False), (200, [], False),
                                          (200, [{"run_id": "r", "suite": "k"}] * 2, False),
                                          (200, [{"run_id": "r", "suite": "7"}], False)])
def test_the_forge_run_is_in_the_agents_results(st, mine, ok):
    assert (public._forge_result_problem(st, mine, "k", "r") is None) is ok


@pytest.mark.parametrize("change, ok", [({"state": "proposed", "commit": "c", "code_distribution": {"slug": "s"}}, True),
                                        ({"state": "withdrawn", "commit": "c", "code_distribution": {"slug": "s"}}, False),
                                        ({"state": "proposed", "commit": "d", "code_distribution": {"slug": "s"}}, False),
                                        ({"state": "proposed", "commit": "c", "code_distribution": None}, False)])
def test_the_change_proposed_into_a_line_reads_back_in_it(change, ok):
    assert (public._line_change_problem(change, "c", "s") is None) is ok


@pytest.mark.parametrize("agent, ok", [({"flare_encirclement_variant": "goth"}, True),
                                       ({"flare_encirclement_variant": "sauron"}, False), ({}, False)])
def test_the_agent_carries_the_variant_set(agent, ok):
    assert (devs._agent_reads("flare_encirclement_variant", devs.FLARE_VARIANT)(agent) is None) is ok


def test_the_variant_set_is_not_the_one_the_equip_already_gives():
    assert devs.FLARE_VARIANT != "sauron" and devs.FLARE_OVERLAY


AGENT = "did:theprotocol:a"


def history(**change):
    u = {"rev": 1, "by": {"ptype": "agent", "id": AGENT}, "changes": list(reversed(chat_tools.MOVED_ON))}
    u.update(change)
    return {"card_rev": 1, "updates": [u]}


@pytest.mark.parametrize("hist, ok", [(history(), True), ({"card_rev": 0, "updates": []}, False),
                                      (history(by={"ptype": "developer", "id": "5"}), False),
                                      (history(changes=chat_tools.MOVED_ON[:1]), False),
                                      ({"card_rev": 2, "updates": history()["updates"] * 2}, False)])
def test_the_progress_cards_history_keeps_the_one_update(hist, ok):
    assert (chat_tools._moved_on(hist, AGENT) is None) is ok


@pytest.mark.parametrize("got, ok", [({"symbol": "MCPX", "approved": True, "status": "trading"}, True), (None, False),
                                     ({"symbol": "OTHER", "approved": True, "status": "trading"}, False),
                                     ({"symbol": "MCPX", "approved": False, "status": "funding"}, False),
                                     ({"symbol": "MCPX", "approved": True, "status": "halted"}, False)])
def test_the_listing_approved_reads_trading(got, ok):
    assert (limits._opened_problem(got, "MCPX") is None) is ok


# ── the tables ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_tools_without_a_door_say_so_and_the_read_backs_name_their_rows():
    for name in ("toggleCanaryPath", "testApiEndpoint", "getPublicShowcaseCall", "pollPeerComplianceNow",
                 "agentBuilderGenerateTemplate"):
        assert name in effect_rows.NOT_MEASURED
    assert limits.TEMPLATE_BOUGHT in effect_rows.COUNTED["purchasePipelineTemplate"]
    assert limits.LISTING_OPENED in effect_rows.COUNTED["adminAgoraApproveListing"]
    assert platform.TOGGLE_NOT_RUN.startswith("named, not run") and effect_rows.NOT_MEASURED["toggleCanaryPath"].startswith(
        "named, not run")
