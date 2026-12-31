"""90-MZ: instantiateContractTemplate asked by somebody without the right. The author makes its template private and the sentinel
instantiates it: refused for who asks (401 or 403 with the door's words), the sentinel's own offers then hold none of the template, and
the template is unlisted again for the sentinel's own instantiation (earned_agent_public._hidden_template_refused, _template_offer).
Offline: a stand-in of the routes the step calls, honest and with one lie each. 90-MV: the sentinel already holds the run's own
engagement offer, whose title carries the tag the list is asked with; it is no offer of the template."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any, Dict

import pytest

from agentvault_registry.api_tests.contracts import earned_agent_public as public
from agentvault_registry.api_tests.contracts import earned_fixtures as ef

TPL, TAG, AUTHOR, SENTINEL = "tpl-1", "t9z", "jwt-author", "jwt-sentinel"
ENGAGED = "c-engage"          # 90-MV: the run's own engagement offer, made before the template step


def _body(obj: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(obj)}], "structuredContent": obj}}


def _parse(b: Dict[str, Any]) -> Any:
    try:
        return json.loads(b["result"]["content"][0]["text"])
    except Exception:                                                  # noqa: BLE001
        return {}


class _Routes:
    """The template's visibility, the sentinel's offers, and the lie this run tells."""

    def __init__(self, lie: str = ""):
        self.lie, self.visibility, self.offers, self.calls = lie, "unlisted", {}, []
        self.offers[ENGAGED] = {"id": ENGAGED, "client_did": "did:sentinel", "origin_surface": "engagement",
                                "status": "completed", "title": f"MCP tester engagement {TAG}",
                                "terms": {"probe": "MCP tester, completed in the same run"}}

    def _offer(self) -> Dict[str, Any]:
        cid = f"c-{len(self.offers) + 1}"
        self.offers[cid] = {"id": cid, "client_did": "did:sentinel", "origin_surface": "template", "status": "offered",
                            "title": f"MCP tester template {TAG}", "terms": {"template_provenance": {"template_id": TPL}}}
        return self.offers[cid]

    async def rpc(self, tool: str, args: Dict[str, Any], jwt: str = "", timeout: int = 20):
        self.calls.append(tool)
        if tool == public.INSTANTIATE:
            if self.visibility == "private" and args["agent_jwt"] != AUTHOR and self.lie != "hidden_taken":
                if self.lie == "hidden_refused_but_made":
                    self._offer()
                if self.lie == "hidden_refused_for_state":
                    return False, _body({"error": "HTTP 409: No published version to instantiate"}), "409"
                if self.lie == "hidden_refused_by_another_gate":
                    return False, _body({"error": "HTTP 403: Contract engagement is suspended for this agent"}), "403"
                if self.lie == "permission_first":
                    return False, _body({"error": "HTTP 403: Agent lacks required permission: contracts.engage"}), "403"
                return False, _body({"error": "HTTP 403: Not visible to you"}), "403"
            return True, _body(self._offer()), "201"
        if tool == "theprotocol_listContracts":
            assert args["scope"] == "mine" and args["role"] == "client" and args["q"] == TAG
            if self.lie == "list_unread":
                return False, _body({"error": "HTTP 500: boom"}), "500"
            return True, _body({"items": [o for o in self.offers.values() if TAG in o["title"]], "next_cursor": None}), "200"
        if tool == "theprotocol_getContractV2":
            return True, _body(self.offers[args["contract_id"]]), "200"
        raise AssertionError(tool)

    async def rpc_admin(self, tool: str, args: Dict[str, Any], jwt: str = "", timeout: int = 20):
        assert tool == "theprotocol_adminRequest"
        if args["method"] == "PATCH" and args["endpoint"] == f"/api/v1/contracts/templates/{TPL}":
            assert args["developer_jwt"] == AUTHOR
            want = args["body"]["visibility"]
            if (self.lie == "private_refused" and want == "private") or (self.lie == "private_stuck" and want == "unlisted"):
                return True, _body({"status_code": 403, "response": {"detail": "no"}}), "200"
            self.visibility = want
            return True, _body({"status_code": 200, "response": {"visibility": want}}), "200"
        if args["method"] == "POST" and args["endpoint"].endswith("/cancel"):
            self.offers.pop(args["endpoint"].split("/")[-2], None)
            return True, _body({"status_code": 200, "response": {"status": "cancelled"}}), "200"
        raise AssertionError(args)


def _run(lie: str = ""):
    w, out = _Routes(lie), {}
    bag = SimpleNamespace(rpc_admin=w.rpc_admin, developer_jwt="dev", sentinel_did="did:sentinel")
    made = asyncio.run(public._template_offer(w.rpc, _parse, bag, out, TAG, SENTINEL, "did:provider", AUTHOR, TPL))
    return w, out, made


ROW = ef.refusal_row(public.INSTANTIATE, public.HIDDEN)


def test_the_private_template_is_refused_for_who_asks_and_the_unlisted_one_instantiated():
    w, out, made = _run()
    assert out[ROW].get("healthy") is True, out[ROW]
    assert out[public.INSTANTIATE].get("healthy") is True, out[public.INSTANTIATE]
    assert w.visibility == "unlisted" and list(w.offers) == [ENGAGED, made]


@pytest.mark.parametrize("lie, words", [("hidden_taken", "expected 4xx, got 201"),
                                        ("hidden_refused_but_made", "holds an offer made from the private template"),
                                        ("hidden_refused_for_state", "with HTTP 409, not one of [401, 403]"),
                                        ("hidden_refused_by_another_gate", "the answer does not say 'Not visible to you'")])
def test_a_private_template_let_through_made_or_refused_for_another_reason_is_red(lie, words):
    w, out, made = _run(lie)
    assert out[ROW].get("healthy") is False and words in str(out[ROW].get("fail_reason")), out[ROW]
    assert out[public.INSTANTIATE].get("healthy") is True, out[public.INSTANTIATE]
    assert list(w.offers) == [ENGAGED, made], "an offer the refused ask made is withdrawn, the run's own offer is kept"


@pytest.mark.parametrize("lie, row_says", [("permission_first", "agent permission check answered first"),
                                           ("private_refused", "could not make its template private"),
                                           ("list_unread", "offers could not be read")])
def test_what_keeps_the_rule_unreached_is_not_measured_and_said(lie, row_says):
    w, out, _made = _run(lie)
    assert out[ROW].get("skip_reason") and row_says in out[ROW]["skip_reason"], out[ROW]
    assert out[public.INSTANTIATE].get("healthy") is True


def test_a_template_left_private_leaves_the_instantiation_unmeasured():
    w, out, made = _run("private_stuck")
    assert made is None and "unlisted again" in out[public.INSTANTIATE]["skip_reason"]
    assert w.calls.count(public.INSTANTIATE) == 1


def test_90mv_the_runs_own_offer_with_the_tag_in_its_title_is_no_offer_of_the_private_template():
    """90-MV: the list asked with the tag also gives the run's own engagement offer. Judged by its title it was taken for an
    offer of the private template, cancelled, and the row went red. Only template_provenance's template_id counts."""
    w, out, made = _run()
    assert out[ROW].get("healthy") is True and not out[ROW].get("fail_reason"), out[ROW]
    assert ENGAGED in w.offers and w.offers[ENGAGED]["status"] == "completed"       # never cancelled
    w, out, made = _run("hidden_refused_but_made")
    assert out[ROW].get("healthy") is False and "holds an offer made from the private template" in out[ROW]["fail_reason"]
    assert ENGAGED in w.offers and list(w.offers) == [ENGAGED, made]               # the template's offer alone is withdrawn
