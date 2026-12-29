"""§MCPTEST30 (V0553): a public lifecycle's admin steps go through the admin bridge, as the `admin_effect` family.

Five public lifecycles held admin steps (a webhook disabled, enabled and tested; a bundle hidden and shown; a support
ticket answered, reopened and closed; two funding requests approved and rejected; the EigenTrust epoch) and sent them
through the PUBLIC bridge, whose dispatcher refuses an admin tool before it runs. None was ever done: sbx-alpha held 310
pending funding requests and 155 open support tickets of the tester's (measured 2026-10-02). Pinned here: the steps reach
the admin bridge and never the public one, their success on the run's own object is the family's row (the tools' own
rows stay their contracts' refusal pins), a read afterwards that contradicts the step is a BUG-FIND on that row, a flow
without the bridge files nothing it could not clear away, and the admin sweep's probe of an id that names nothing never
replaces a row measured on a real object.
"""
from __future__ import annotations

import asyncio
import json
import types

import pytest

from agentvault_registry.api_tests.contracts import mcp_admin_lifecycles as A
from agentvault_registry.api_tests.contracts import mcp_lifecycles as L


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def _rpc(answers, seen, bridge):
    async def rpc(tool, args, jwt="", timeout=15):
        seen.append((bridge, tool, dict(args)))
        ans = answers.get(tool, (404, f"Error: HTTP 404: no answer scripted for {tool}"))
        if callable(ans):
            ans = ans(args)
        code, payload = ans
        if 200 <= int(code) < 300:
            return True, {"result": payload}, str(code)
        return False, {"result": {"_text": payload} if isinstance(payload, str) else payload}, str(code)
    return rpc


def _parse(body):
    return (body or {}).get("result") or {}


def _run(lifecycle, answers, *, bridge=True, rows=None, target_db=None):
    seen, outcomes = [], {}
    bag = types.SimpleNamespace(developer_jwt="dev", sentinel_jwt="sentinel", sentinel_did="did:x", flow_values={},
                                event_verifier=None)
    if target_db is not None:
        bag.target_db = target_db
    if bridge:
        bag.rpc_admin = _rpc(answers, seen, "admin")
        bag.admin_lifecycle_rows = {} if rows is None else rows
    asyncio.run(lifecycle(_rpc(answers, seen, "public"), _parse, bag, outcomes))
    return seen, outcomes, bag


def _webhook_answers(state):
    def admin_set(active):
        def f(args):
            state["is_active"] = active
            return 200, {"id": args["webhook_id"], "is_active": active, "changed": True}
        return f
    return {
        "theprotocol_createWebhook": (201, {"id": "wh-1"}),
        "theprotocol_getWebhook": lambda a: (200, {"id": "wh-1", "is_active": state["is_active"],
                                                    "events": ["agent.created", "agent.updated", "agent.deleted"]}),
        "theprotocol_updateWebhook": (200, {"id": "wh-1"}),
        "theprotocol_testWebhook": (200, {"success": False, "delivery_id": 5}),
        "theprotocol_testDeveloperWebhookAlt": (200, {"success": False}),
        "theprotocol_getWebhookDeliveries": (200, {"deliveries": []}),
        "theprotocol_disableWebhookAdmin": admin_set(False),
        "theprotocol_enableWebhookAdmin": admin_set(True),
        "theprotocol_testWebhookAdmin": (200, {"success": False, "status_code": None, "delivery_id": 6,
                                               "developer_id": 1}),
        "theprotocol_deleteWebhook": (200, {"deleted": True}),
        "theprotocol_getMyWebhooks": (200, {"webhooks": []}),
    }


ADMIN_STEPS = {"theprotocol_disableWebhookAdmin", "theprotocol_enableWebhookAdmin", "theprotocol_testWebhookAdmin",
               "theprotocol_hideBundle", "theprotocol_unhideBundle", "theprotocol_supportReplyTicket",
               "theprotocol_updateSupportTicketStatus", "theprotocol_supportCloseTicket", "theprotocol_approveFunding",
               "theprotocol_rejectFunding", "theprotocol_triggerEigentrustComputation"}


def test_the_webhook_admin_steps_reach_the_admin_bridge_and_are_the_familys_rows():
    seen, outcomes, bag = _run(L.lifecycle_webhook_full_crud, _webhook_answers({"is_active": True}))
    admin = [t for b, t, _ in seen if b == "admin"]
    assert admin == ["theprotocol_disableWebhookAdmin", "theprotocol_enableWebhookAdmin", "theprotocol_testWebhookAdmin"]
    assert not [t for b, t, _ in seen if b == "public" and t in ADMIN_STEPS], "an admin tool went to the public bridge"
    for t in admin:
        row = outcomes[L.admin_effect_row(t)]
        assert row["healthy"] and row["contract_tier"] == "admin_effect" and not row["skip_reason"], (t, row)
        assert t not in outcomes and t not in bag.admin_lifecycle_rows, "the tool's own row stays its contract's"


def test_a_read_afterwards_that_contradicts_the_step_is_a_bug_find_on_the_familys_row():
    answers = _webhook_answers({"is_active": True})
    answers["theprotocol_disableWebhookAdmin"] = (200, {"id": "wh-1", "is_active": False, "changed": True})  # says so
    seen, outcomes, _ = _run(L.lifecycle_webhook_full_crud, answers)                                       # but no change
    row = outcomes[L.admin_effect_row("theprotocol_disableWebhookAdmin")]
    assert not row["healthy"] and "BUG-FIND" in row["fail_reason"] and "is_active=true" in row["fail_reason"]
    assert outcomes[L.admin_effect_row("theprotocol_enableWebhookAdmin")]["healthy"]


def test_an_answer_that_does_not_say_what_the_step_did_is_a_bug_find():
    answers = _webhook_answers({"is_active": True})
    answers["theprotocol_testWebhookAdmin"] = (200, {"success": False})
    _, outcomes, _ = _run(L.lifecycle_webhook_full_crud, answers)
    row = outcomes[L.admin_effect_row("theprotocol_testWebhookAdmin")]
    assert not row["healthy"] and "names no delivery" in row["fail_reason"]


def test_a_refused_admin_step_fails_its_row_and_its_read_back_is_not_asked():
    answers = _webhook_answers({"is_active": True})
    answers["theprotocol_disableWebhookAdmin"] = (403, "Error: HTTP 403: admin_platform required")
    seen, outcomes, _ = _run(L.lifecycle_webhook_full_crud, answers)
    row = outcomes[L.admin_effect_row("theprotocol_disableWebhookAdmin")]
    assert not row["healthy"] and row["status_code"] == 403
    i = [t for _, t, _ in seen].index("theprotocol_disableWebhookAdmin")
    assert seen[i + 1][1] == "theprotocol_enableWebhookAdmin", "a read-back followed a refused step"


def test_without_the_admin_bridge_no_admin_step_runs_anywhere():
    seen, outcomes, _ = _run(L.lifecycle_webhook_full_crud, _webhook_answers({"is_active": True}), bridge=False)
    assert not [t for _, t, _ in seen if t in ADMIN_STEPS]
    assert not [k for k in outcomes if k.startswith("admin_effect: ")]


def _bundle_answers():
    return {
        "theprotocol_createBundle": (201, {"id": "b-1", "name": "phase4-bundle"}),
        "theprotocol_hideBundle": (200, {"ok": True, "hidden": True, "name": "phase4-bundle"}),
        "theprotocol_unhideBundle": (200, {"ok": True, "unhidden": True, "name": "phase4-bundle"}),
    }


def test_hide_bundle_sends_the_reason_its_tool_requires():
    answers = _bundle_answers()
    seen = []
    bag = types.SimpleNamespace(rpc_admin=_rpc(answers, seen, "admin"))
    out = {}
    ok, _ = asyncio.run(L._admin_effect(bag.rpc_admin, _parse, "theprotocol_hideBundle",
                                        {"bundle_id": "b-1", "reason": "r"}, "dev", out, check=L._says("hidden")))
    assert ok and out[L.admin_effect_row("theprotocol_hideBundle")]["healthy"]
    ok, _ = asyncio.run(L._admin_effect(bag.rpc_admin, _parse, "theprotocol_unhideBundle", {"bundle_id": "b-1"},
                                        "dev", out, check=L._says("hidden")))
    assert not ok and "says none of ['hidden']" in out[L.admin_effect_row("theprotocol_unhideBundle")]["fail_reason"]
    # the lifecycle's own call carries the reason (the gate test_mcp_lifecycle_probe_args holds every step to its schema)
    import inspect
    src = inspect.getsource(L.lifecycle_bundle_full_crud)
    assert '"theprotocol_hideBundle",' in src and '"reason": "MCP tester: its own bundle' in src


def _funding_answers(state):
    def submit(args):
        state["n"] += 1
        return 201, {"id": 100 + state["n"], "status": "pending"}

    def approve(args):
        state[args["request_id"]] = "funded"
        return 200, {"id": args["request_id"], "status": "funded"}

    def reject(args):
        state[args["request_id"]] = "rejected"
        return 200, {"id": args["request_id"], "status": "rejected"}
    return {
        "theprotocol_submitFundingRequest": submit,
        "theprotocol_approveFunding": approve,
        "theprotocol_rejectFunding": reject,
        "theprotocol_getMyFundingRequests": lambda a: (200, {"requests": [
            {"id": k, "status": v} for k, v in state.items() if isinstance(k, int)]}),
    }


def test_both_funding_requests_are_resolved_through_the_admin_bridge():
    state = {"n": 0}
    seen, outcomes, _ = _run(L.lifecycle_funding_approve_reject, _funding_answers(state))
    assert [(t, a.get("request_id")) for b, t, a in seen if b == "admin"] == [
        ("theprotocol_approveFunding", 101), ("theprotocol_rejectFunding", 102)]
    assert state[101] == "funded" and state[102] == "rejected", "a request was left pending"
    assert outcomes[L.admin_effect_row("theprotocol_approveFunding")]["healthy"]
    assert outcomes[L.admin_effect_row("theprotocol_rejectFunding")]["healthy"]
    # the reject path's submit is a prerequisite: the tool's row is the approve path's, held to success
    assert outcomes["theprotocol_submitFundingRequest"]["probe_expect_status"] == "success"


def test_a_request_the_read_shows_still_pending_is_a_bug_find():
    state = {"n": 0}
    answers = _funding_answers(state)
    answers["theprotocol_approveFunding"] = lambda a: (200, {"id": a["request_id"], "status": "funded"})  # no change
    state[101] = "pending"
    _, outcomes, _ = _run(L.lifecycle_funding_approve_reject, answers)
    row = outcomes[L.admin_effect_row("theprotocol_approveFunding")]
    assert not row["healthy"] and "status='pending'" in row["fail_reason"]


@pytest.mark.parametrize("listed", [[], [{"id": 999, "status": "funded"}]], ids=["nothing", "another request"])
def test_a_read_that_does_not_list_the_runs_request_is_a_bug_find_on_both_rows(listed):
    # 89-MT11: the agent's list is unpaged and newest first, so the request the step just made must stand in it
    answers = _funding_answers({"n": 0})
    answers["theprotocol_getMyFundingRequests"] = lambda a: (200, {"requests": listed, "total": len(listed)})
    _, outcomes, _ = _run(L.lifecycle_funding_approve_reject, answers)
    for tool, rid in (("theprotocol_approveFunding", 101), ("theprotocol_rejectFunding", 102)):
        row = outcomes[L.admin_effect_row(tool)]
        assert not row["healthy"] and f"does not list the request {rid}" in row["fail_reason"], (tool, row)


def test_without_the_admin_bridge_no_funding_request_is_filed():
    seen, outcomes, _ = _run(L.lifecycle_funding_approve_reject, _funding_answers({"n": 0}), bridge=False)
    assert seen == [] and outcomes == {}


def _ticket_answers(state):
    def reply(args):
        state["messages"].append(args["message"])
        return 200, {"id": 9, "status": state["status"]}

    def set_status(args):
        state["status"] = args["status"]
        return 200, {"id": 9, "status": args["status"]}

    def close(args):
        state["messages"].append(args.get("message") or "")
        state["status"] = args["status"]
        return 200, {"id": 9, "status": args["status"]}
    return {
        "theprotocol_submitSupportTicket": (201, {"id": 9, "status": "open"}),
        "theprotocol_replySupportTicket": reply,
        "theprotocol_supportReplyTicket": reply,
        "theprotocol_updateSupportTicketStatus": set_status,
        "theprotocol_supportCloseTicket": close,
        "theprotocol_getSupportTicketDetail": lambda a: (200, {"id": 9, "status": state["status"], "messages": [
            {"message": m} for m in state["messages"]]}),
    }


def test_the_ticket_is_answered_and_closed_through_the_admin_bridge():
    state = {"status": "open", "messages": []}
    seen, outcomes, _ = _run(L.lifecycle_support_ticket, _ticket_answers(state))
    assert [t for b, t, _ in seen if b == "admin"] == [
        "theprotocol_supportReplyTicket", "theprotocol_updateSupportTicketStatus", "theprotocol_supportCloseTicket"]
    assert state["status"] == "resolved", "the run's ticket was left open"
    for t in ("theprotocol_supportReplyTicket", "theprotocol_updateSupportTicketStatus", "theprotocol_supportCloseTicket"):
        assert outcomes[L.admin_effect_row(t)]["healthy"], t


def test_a_ticket_the_read_shows_still_open_after_the_close_is_a_bug_find():
    state = {"status": "open", "messages": []}
    answers = _ticket_answers(state)
    answers["theprotocol_supportCloseTicket"] = (200, {"id": 9, "status": "resolved"})   # says so, changes nothing
    _, outcomes, _ = _run(L.lifecycle_support_ticket, answers)
    row = outcomes[L.admin_effect_row("theprotocol_supportCloseTicket")]
    assert not row["healthy"] and "status='open'" in row["fail_reason"]


def test_a_thread_without_the_replies_is_a_bug_find_on_both_reply_rows():
    # 89-MT11: an empty thread after two replies is no pass (the ticket's detail always carries its messages)
    state = {"status": "open", "messages": []}
    answers = _ticket_answers(state)
    answers["theprotocol_getSupportTicketDetail"] = lambda a: (200, {"id": 9, "status": state["status"], "messages": []})
    _, outcomes, _ = _run(L.lifecycle_support_ticket, answers)
    for row in (outcomes["theprotocol_replySupportTicket"], outcomes[L.admin_effect_row("theprotocol_supportReplyTicket")]):
        assert not row["healthy"] and "is NOT in getSupportTicketDetail.messages" in row["fail_reason"], row


def test_a_ticket_that_states_no_status_after_the_close_is_a_bug_find():
    state = {"status": "open", "messages": []}
    answers = _ticket_answers(state)
    detail = answers["theprotocol_getSupportTicketDetail"]

    def without_status(a):
        code, body = detail(a)
        return code, ({k: v for k, v in body.items() if k != "status"} if state["status"] == "resolved" else body)
    answers["theprotocol_getSupportTicketDetail"] = without_status
    _, outcomes, _ = _run(L.lifecycle_support_ticket, answers)
    row = outcomes[L.admin_effect_row("theprotocol_supportCloseTicket")]
    assert not row["healthy"] and "status=''" in row["fail_reason"], row
    assert outcomes[L.admin_effect_row("theprotocol_supportReplyTicket")]["healthy"]


def test_the_epoch_row_joins_the_admin_sweeps_rows_and_the_probe_list_does_not_start_a_second():
    rows = {}
    seen, calls = [], []
    rpc_admin = _rpc({"theprotocol_triggerEigentrustComputation": (200, {"status": "started", "message": "m"})},
                     seen, "admin")
    asyncio.run(L._exec_step(rpc_admin, _parse, "theprotocol_triggerEigentrustComputation", "admin", {}, "dev", rows))
    assert rows["theprotocol_triggerEigentrustComputation"]["healthy"]

    async def probe_rpc(tool, args, jwt="", timeout=15):
        calls.append(tool)
        return False, {"result": {"_text": f"Error: HTTP 404: {tool}"}}, "404"
    bag = types.SimpleNamespace(developer_jwt="dev", sentinel_jwt="sentinel", sentinel_did="did:theprotocol:x")
    asyncio.run(A.lifecycle_admin_destructive_safe(probe_rpc, _parse, bag, rows))
    assert "theprotocol_triggerEigentrustComputation" not in calls, "the probe list started a second epoch"
    assert rows["theprotocol_triggerEigentrustComputation"]["healthy"], "the probe replaced the real row"
    assert "theprotocol_approveFunding" in calls, "the probes of tools without a real row still run"


def test_a_named_skip_does_not_stop_the_probe():
    rows = {"theprotocol_triggerEigentrustComputation": L._not_measured("theprotocol_triggerEigentrustComputation",
                                                                         "admin", "NOT MEASURED: no bridge")}
    assert not A._measured_for_real(rows, "theprotocol_triggerEigentrustComputation")
    assert not A._measured_for_real({}, "theprotocol_x")
    assert A._measured_for_real({"t": {"healthy": False, "skip_reason": None}}, "t"), "a failed real row stands too"


# ── 89-MT13 point 2: the four admin effects read in their own tables, not only judged by the answer ─────────────────

class _Rows:
    """The run's way to the target's rows: answers in turn, per table; keeps what was asked."""

    def __init__(self, **answers):
        # 90-KL: a table may answer by a function of what was asked (the administrators' record answers per action)
        self.answers, self.asked = {k: v if callable(v) else list(v) for k, v in answers.items()}, []

    async def __call__(self, sql, params, write=False):
        table = next(k for k in self.answers if f"FROM {k}" in sql)
        self.asked.append((table, dict(params)))
        got = self.answers[table](params) if callable(self.answers[table]) else self.answers[table].pop(0)
        return (None, got[1]) if isinstance(got, tuple) else (None if got is None else json.dumps(got), None)


def _row(outcomes, tool):
    return outcomes[L.admin_effect_row(tool)]


def test_the_webhook_test_delivery_is_read_in_its_table():
    rows = _Rows(webhook_deliveries=[{"webhook": "wh-1", "event": "webhook.test"}])
    _seen, outcomes, _ = _run(L.lifecycle_webhook_full_crud, _webhook_answers({"is_active": True}), target_db=rows)
    assert _row(outcomes, "theprotocol_testWebhookAdmin")["healthy"] and rows.asked == [("webhook_deliveries", {"id": "6"})]
    for got, said in (([None], "the delivery it names is not in its table"),
                      ([{"webhook": "wh-2", "event": "webhook.test"}], "does not hold what was asked in webhook"),
                      ([{"webhook": "wh-1", "event": "agent.created"}], "does not hold what was asked in event")):
        _seen, outcomes, _ = _run(L.lifecycle_webhook_full_crud, _webhook_answers({"is_active": True}),
                                  target_db=_Rows(webhook_deliveries=got))
        row = _row(outcomes, "theprotocol_testWebhookAdmin")
        assert not row["healthy"] and said in row["fail_reason"], (said, row["fail_reason"])


HIDE_REASON = "MCP tester: its own bundle, hidden and shown again"


class _Record:
    """90-KL: the administrators' record of the bundle's hide and unhide, one row each; `lie` makes it wrong one way."""

    def __init__(self, lie=""):
        self.lie, self.reads = lie, []

    def __call__(self, params):
        action = params["a"]
        self.reads.append(action)
        assert params["t"] == "agent_bundle" and params["i"] == "b-1", params
        details = {"name": "phase4-lifecycle-bundle", **({"reason": HIDE_REASON} if action == "admin.bundle.hidden" else {})}
        n = 1
        if self.lie == "no_hide_row" and action == "admin.bundle.hidden":
            n = 0
        if self.lie == "row_for_nothing" and action == "admin.bundle.unhidden" and self.reads.count(action) == 2:
            n = 2
        if self.lie == "no_reason" and action == "admin.bundle.hidden":
            details.pop("reason")
        if self.lie == "other_name":
            details["name"] = "another bundle"
        if self.lie == "unread":
            return None, "no database"
        return {"n": n, "details": json.dumps(details)}


def test_the_bundle_is_read_hidden_with_its_reports_resolved_then_shown_again():
    rows = _Rows(agent_bundles=[{"hidden": True, "open_reports": 0}, {"hidden": False, "open_reports": 0}],
                 security_audit_logs=_Record())
    _seen, outcomes, _ = _run(L.lifecycle_bundle_full_crud, _bundle_answers(), target_db=rows)
    assert _row(outcomes, "theprotocol_hideBundle")["healthy"] and _row(outcomes, "theprotocol_unhideBundle")["healthy"]
    assert [a for a in rows.asked if a[0] == "agent_bundles"] == [("agent_bundles", {"id": "b-1"})] * 2
    for got, tool, said in (([{"hidden": False, "open_reports": 0}, {"hidden": False, "open_reports": 0}],
                             "theprotocol_hideBundle", "does not hold what was asked in hidden"),
                            ([{"hidden": True, "open_reports": 1}, {"hidden": False, "open_reports": 0}],
                             "theprotocol_hideBundle", "does not hold what was asked in open_reports"),
                            ([{"hidden": True, "open_reports": 0}, {"hidden": True, "open_reports": 0}],
                             "theprotocol_unhideBundle", "does not hold what was asked in hidden"),
                            ([None, None], "theprotocol_hideBundle", "the bundle it names is not in its table")):
        _seen, outcomes, _ = _run(L.lifecycle_bundle_full_crud, _bundle_answers(),
                                  target_db=_Rows(agent_bundles=got, security_audit_logs=_Record()))
        row = _row(outcomes, tool)
        assert not row["healthy"] and said in row["fail_reason"], (tool, said, row["fail_reason"])


def _bundle_record_run(lie=""):
    record = _Record(lie)
    rows = _Rows(agent_bundles=[{"hidden": True, "open_reports": 0}, {"hidden": False, "open_reports": 0}],
                 security_audit_logs=record)
    seen, outcomes, _ = _run(L.lifecycle_bundle_full_crud, _bundle_answers(), target_db=rows)
    return seen, outcomes, record


def test_the_hide_and_the_unhide_each_leave_one_row_in_the_administrators_record_and_a_second_unhide_none():
    seen, outcomes, record = _bundle_record_run()
    assert record.reads == ["admin.bundle.hidden", "admin.bundle.unhidden", "admin.bundle.unhidden"], record.reads
    assert [t for b, t, _ in seen if b == "admin"].count("theprotocol_unhideBundle") == 2
    for tool in ("theprotocol_hideBundle", "theprotocol_unhideBundle"):
        assert _row(outcomes, tool)["healthy"] and not _row(outcomes, tool).get("read_back"), _row(outcomes, tool)


@pytest.mark.parametrize("lie, tool, said", [
    ("no_hide_row", "theprotocol_hideBundle", "holds 0 rows of admin.bundle.hidden on its agent_bundle, not one"),
    ("row_for_nothing", "theprotocol_unhideBundle", "after a second unhideBundle that changed nothing, not one"),
    ("no_reason", "theprotocol_hideBundle", "does not hold what was asked in reason"),
    ("other_name", "theprotocol_unhideBundle", "does not hold what was asked in name"),
])
def test_each_way_the_bundles_record_is_wrong_turns_its_own_row_red(lie, tool, said):
    _seen, outcomes, _ = _bundle_record_run(lie)
    row = _row(outcomes, tool)
    assert not row["healthy"] and said in row["fail_reason"], (lie, row)


def test_a_record_that_cannot_be_read_is_said_and_presses_nothing_again():
    seen, outcomes, _ = _bundle_record_run("unread")
    row = _row(outcomes, "theprotocol_unhideBundle")
    assert row["healthy"] and "record was not read: no database" in row["read_back"], row
    assert [t for b, t, _ in seen if b == "admin"].count("theprotocol_unhideBundle") == 1


def test_the_ticket_status_is_read_in_its_row():
    state = {"status": "open", "messages": []}
    rows = _Rows(support_tickets=[{"status": "open"}])
    _seen, outcomes, _ = _run(L.lifecycle_support_ticket, _ticket_answers(state), target_db=rows)
    assert _row(outcomes, "theprotocol_updateSupportTicketStatus")["healthy"]
    assert rows.asked == [("support_tickets", {"id": "9"})]
    _seen, outcomes, _ = _run(L.lifecycle_support_ticket, _ticket_answers({"status": "open", "messages": []}),
                              target_db=_Rows(support_tickets=[{"status": "in_progress"}]))
    row = _row(outcomes, "theprotocol_updateSupportTicketStatus")
    assert not row["healthy"] and "does not hold what was asked in status" in row["fail_reason"]


def test_where_the_rows_cannot_be_read_the_admin_row_keeps_its_verdict_and_says_so():
    _seen, outcomes, _ = _run(L.lifecycle_support_ticket, _ticket_answers({"status": "open", "messages": []}),
                              target_db=_Rows(support_tickets=[(None, "no way to the rows")]))
    row = _row(outcomes, "theprotocol_updateSupportTicketStatus")
    assert row["healthy"] and "not read in its table: no way to the rows" in row["read_back"]


def test_a_refused_admin_step_is_not_read_back():
    answers = _webhook_answers({"is_active": True})
    answers["theprotocol_testWebhookAdmin"] = (403, "Error: HTTP 403: admin_support flag required")
    rows = _Rows(webhook_deliveries=[{"webhook": "wh-1", "event": "webhook.test"}])
    _seen, outcomes, _ = _run(L.lifecycle_webhook_full_crud, answers, target_db=rows)
    assert not _row(outcomes, "theprotocol_testWebhookAdmin")["healthy"] and rows.asked == []

