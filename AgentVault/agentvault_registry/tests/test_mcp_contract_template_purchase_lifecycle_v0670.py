"""V0670 70-T2 (Guild gwo_b74a06e10ade0bf3987dcb1d): the contract-template purchase earns its lifecycle row (earned_agent_public.lifecycle_earned_contract_template_purchase),
in the shape of scratchpad/mcpsel/probe_contract_template_purchase.py (V0669: 8 of 8 on sbx-alpha).

Where the target states "sandbox" and has contract templates on: an author (the runner's admin developer's agent, the publishing role for an hour) publishes a 0.01
purchase-priced template; a funded buyer (an agent of a throwaway developer) buys it through the TOOL (purchaseContractTemplate). The tool's own row is healthy only when the
answer is ok at the price, the buyer's balance fell by the price and the author's rose by it, and a SECOND purchase reads "already purchased" and moves nothing (the record
is done). The ledger's delta is read around it and kept in a row of its own (`contract_template: ...`). A fake registry keeps the route's state machine and the balances.
RED before: the lifecycle and the tool did not exist.
"""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_agent_public as E
from agentvault_registry.api_tests.contracts import earned_fixtures as ef
from agentvault_registry.api_tests.contracts.mcp_contracts import get_contract

TOOL = "theprotocol_purchaseContractTemplate"
PRICE = Decimal("0.01")


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _World:
    """The registry as the lifecycle sees it: agents and balances, a priced template, a purchase record per buyer, the supply audit."""

    def __init__(self, *, env="sandbox", templates_on=True, second_pays_again=False, author_never_paid=False, delta_after=0.0, delta_unread=False,
                 second_says_nothing=False):
        self.env, self.templates_on = env, templates_on
        self.second_pays_again, self.author_never_paid, self.delta_after = second_pays_again, author_never_paid, delta_after
        self.delta_unread, self.second_says_nothing = delta_unread, second_says_nothing
        self.bal = {"did:author": Decimal(0), "did:buyer": Decimal(0)}
        self.tpl, self.bought, self.calls, self.reads_of_delta, self.private = None, set(), [], 0, False

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args)))
        if tool == "theprotocol_getPublicRegistryConfig":
            cfg = {} if self.env is None else {"environment": self.env}
            cfg["contract_templates_enabled"] = self.templates_on
            return True, _answer(cfg), "200"
        if tool == "theprotocol_getBatchAgentBalances":
            return True, _answer({"balances": {d: {"balance": format(self.bal[d], "f")} for d in args["agent_dids"]}}), "200"
        if tool == TOOL:
            if args["template_id"] != self.tpl:
                return False, _answer({"detail": "Template not found"}), "404"
            if "did:buyer" in self.bought:
                if self.second_pays_again:
                    self.bal["did:buyer"] -= PRICE
                    self.bal["did:author"] += PRICE
                return True, _answer({"ok": True} if self.second_says_nothing else {"ok": True, "already": "purchased"}), "200"
            self.bought.add("did:buyer")
            self.bal["did:buyer"] -= PRICE
            if not self.author_never_paid:
                self.bal["did:author"] += PRICE
            return True, _answer({"ok": True, "template_id": self.tpl, "price": "0.0100000000", "currency": "SBXA"}), "200"
        raise AssertionError(f"unexpected tool {tool}")

    async def rpc_admin(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args)))
        assert tool == "adminQueryEventStore" or tool == "theprotocol_adminQueryEventStore", tool
        self.reads_of_delta += 1
        if self.delta_unread:
            return False, _answer({"detail": "event store unreachable"}), "503"
        d = 0.0 if self.reads_of_delta == 1 else self.delta_after
        return True, _answer({"status_code": 200, "response": {"delta": d}}), "200"

    async def rest(self, bag, parse, method, endpoint, body=None, **kw):
        self.calls.append((method, endpoint))
        if endpoint.endswith("/authz/roles"):
            assert body["role"] == "legacy-full"
            return 200, {"ok": True}
        if endpoint == "/api/v1/teg/treasury/fund-agent":
            self.bal["did:buyer"] += Decimal(body["amount"])
            return 200, {"ok": True}
        if method == "POST" and endpoint == "/api/v1/contracts/templates":
            assert body["pricing_model"] == "purchase" and Decimal(str(body["price"])) == PRICE and body["visibility"] == "unlisted"
            self.tpl = "ctpl_probe"
            return 201, {"template_id": self.tpl}
        if endpoint.endswith("/versions/1/publish"):
            return 200, {"ok": True}
        if method == "PATCH":
            self.private = body.get("visibility") == "private"
            return 200, {}
        raise AssertionError(f"unexpected call {method} {endpoint}")


def _run(monkeypatch, world):
    closed = []

    class _Throwaways:
        def __init__(self, *a, **k):
            pass

        async def developer(self, role, verify=True):
            return {"access_token": "dev-buyer", "developer_id": 9}

        async def agent(self, dev, label=""):
            who = "did:author" if label == "author" else "did:buyer"
            return {"did": who, "agent_jwt": f"jwt-{label}", "owner_jwt": dev.get("access_token")}

        async def close(self):
            closed.append(True)

    monkeypatch.setattr(ef, "Throwaways", _Throwaways)
    monkeypatch.setattr(E, "_rest", world.rest)
    bag = SimpleNamespace(developer_jwt="admin-dev", developer_id="1", rpc_admin=world.rpc_admin, flow_values={})
    outcomes = {}
    asyncio.run(E.lifecycle_earned_contract_template_purchase(world.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes, closed


DELTA_ROW = "contract_template: the ledger's delta stays 0 around a purchase"


def test_the_tools_own_row_is_healthy_when_the_money_moved_and_a_second_purchase_moves_nothing(monkeypatch):
    w = _World()
    out, closed = _run(monkeypatch, w)
    assert out[TOOL]["healthy"] is True and not out[TOOL].get("skip_reason") and str(out[TOOL]["status_code"]).startswith("2"), out[TOOL]
    assert out[DELTA_ROW]["healthy"] is True
    assert w.bal["did:author"] == PRICE and w.bal["did:buyer"] == Decimal("1.0") - PRICE, "the price moved once, buyer to author"
    assert len([c for c in w.calls if c[0] == TOOL]) == 2, "bought once, then asked again"
    assert w.private is True, "the template is made private again"
    assert closed == [True]


def test_CONTROL_a_purchase_that_pays_the_author_nothing_is_a_bug_find(monkeypatch):
    out, _ = _run(monkeypatch, _World(author_never_paid=True))
    assert out[TOOL]["healthy"] is False and "BUG-FIND" in str(out[TOOL]["fail_reason"]) and "author" in str(out[TOOL]["fail_reason"])


def test_CONTROL_a_second_purchase_that_charges_again_is_a_bug_find(monkeypatch):
    out, _ = _run(monkeypatch, _World(second_pays_again=True))
    assert out[TOOL]["healthy"] is False and "second" in str(out[TOOL]["fail_reason"])


def test_CONTROL_a_second_purchase_that_does_not_say_already_purchased_is_a_bug_find(monkeypatch):
    out, _ = _run(monkeypatch, _World(second_says_nothing=True))
    assert out[TOOL]["healthy"] is False and "already purchased" in str(out[TOOL]["fail_reason"])


def test_CONTROL_a_delta_that_moves_fails_its_own_row_and_an_unread_delta_is_not_measured(monkeypatch):
    out, _ = _run(monkeypatch, _World(delta_after=2.5))
    assert out[DELTA_ROW]["healthy"] is False and "2.5" in str(out[DELTA_ROW]["fail_reason"])
    assert out[TOOL]["healthy"] is True, "the tool's own row does not borrow the ledger's verdict"
    out, _ = _run(monkeypatch, _World(delta_unread=True))
    assert str(out[DELTA_ROW]["skip_reason"]).startswith("NOT MEASURED") and out[DELTA_ROW]["healthy"] is False


@pytest.mark.parametrize("kw,word", [({"env": "production"}, "sandbox"), ({"env": None}, "sandbox"), ({"templates_on": False}, "CONTRACT_TEMPLATES_ENABLED")])
def test_where_it_must_not_run_it_buys_nothing_and_says_why(monkeypatch, kw, word):
    w = _World(**kw)
    out, _ = _run(monkeypatch, w)
    assert str(out[TOOL]["skip_reason"]).startswith("NOT MEASURED") and word in out[TOOL]["skip_reason"]
    assert not [c for c in w.calls if c[0] == TOOL] and w.tpl is None


def test_the_contract_keeps_the_sweeps_refusal_and_names_the_lifecycle():
    c = get_contract(TOOL)
    assert c.tier == "2" and c.expect_status == "error_4xx"
    assert "earned_contract_template_purchase" in (c.success_path_unmeasured or "")
    assert not c.skip_reason, "the tool is called (a refusal that writes nothing), never skipped"


def test_the_lifecycle_is_registered_and_its_row_prefix_is_kept_by_the_sweep():
    assert "earned_contract_template_purchase" in {lc["name"] for lc in E.LIFECYCLES}
    kept = dict(F.kept_lifecycle_rows({DELTA_ROW: {"healthy": True, "status_code": 200}}, set(), set(), lambda _n: False))
    assert DELTA_ROW in kept, "a prefix missing from the sweep's list drops the row unread"
