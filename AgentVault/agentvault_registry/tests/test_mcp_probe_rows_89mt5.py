"""89-MT5: the run makes the rows the list probes need, on a torn-down target only.

The quantum card is held to the product's own checker. The bridge stand-in answers as the four tools used answer.
BASE: the quantum agents, the templates, the purchases, the funds holds and the collusion rings held no row when the
probes asked on a pair, so their filter or page rows were not measured.
"""
from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from agentvault_registry.api_tests.contracts import filter_honesty as FH
from agentvault_registry.api_tests.contracts import mcp_lifecycles as LC
from agentvault_registry.api_tests.contracts import pagination_partition as PP
from agentvault_registry.api_tests.contracts import probe_seeds as S
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import EPHEMERAL_ENV
from agentvault_registry.services import quantum_agent_card as Q
from agentvault_registry.services import reputation_bond as BOND
from agentvault_registry.services.a2a_v1.compat import canonicalize_card_data

BASE_CARD = {"protocolVersion": "1.0", "humanReadableId": "lab/probe", "agentVersion": "1.0.0", "name": "probe",
             "description": "made by the tester", "url": "https://probe.example.org/a2a", "provider": {"name": "x"},
             "capabilities": {"streaming": False}, "authSchemes": [{"scheme": "bearer"}]}


class Target:
    developer_jwt = "admin-jwt"

    def __init__(self, refuse_card: int = 0):
        self.cards: Dict[str, Dict[str, Any]] = {}
        self.calls: List[str] = []
        self.refuse_card = refuse_card

    async def mint_throwaway(self, role):
        return {"access_token": "dev-jwt", "developer_id": 7, "email": "a@example.com", "password": "x"}

    async def rpc(self, tool, args, jwt=None, timeout=30):
        self.calls.append(tool)
        if tool == "theprotocol_createAgent":
            did = f"did:theprotocol:probe:{len(self.cards)}"
            self.cards[did] = copy.deepcopy(BASE_CARD)
            return True, {"did": did, "client_id": "c", "client_secret": "s"}, "200"
        if tool == "theprotocol_getAgentToken":
            return True, {"access_token": "agent-jwt"}, "200"
        raise AssertionError(f"unexpected call {tool}")

    async def rpc_admin(self, tool, args, jwt=None, timeout=30):
        self.calls.append(tool)
        if tool == "theprotocol_forceEmailVerify":
            return True, {}, "200"
        assert tool == "theprotocol_adminRequest" and args["developer_jwt"] == "dev-jwt", (tool, args)
        did = args["endpoint"].rsplit("/", 1)[1]
        if args["method"] == "GET":
            return True, {"status_code": 200, "response": {"card_data": copy.deepcopy(self.cards[did])}}, "200"
        if sum(1 for c in self.cards.values() if c.get("extensions")) + 1 == self.refuse_card:
            return True, {"status_code": 422, "response": {"detail": "the card was refused"}}, "200"
        self.cards[did] = args["body"]["card_data"]
        return True, {"status_code": 200, "response": {}}, "200"


def make(target: Target, *tools: str) -> Dict[str, str]:
    return asyncio.run(S.make_rows(tools, target.rpc, lambda body: body, target))


@pytest.fixture
def torn_down(monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")


def test_the_card_the_run_writes_passes_the_products_own_check_and_is_not_a_paid_card():
    card = S.quantum_card(copy.deepcopy(BASE_CARD))
    assert Q.check(card) == []
    assert Q.check(canonicalize_card_data(copy.deepcopy(card))) == []
    assert BOND.is_paid_card(card) is False, "a paid card would need a reputation bond"
    assert Q.facets(Q.params_from_card(card))


def test_the_card_keeps_what_it_had_and_carries_the_extension_once():
    other = {"uri": "https://example.org/ext", "params": {}}
    card = S.quantum_card(S.quantum_card({**copy.deepcopy(BASE_CARD), "extensions": [other]}))
    assert [e["uri"] for e in card["extensions"]] == [other["uri"], Q.EXTENSION_URI]
    assert card["name"] == BASE_CARD["name"]


def test_on_a_torn_down_target_six_agents_get_a_quantum_card(torn_down):
    target = Target()
    assert make(target, S.QUANTUM) == {}
    assert len(target.cards) == S.QUANTUM_AGENTS == 6 and all(Q.check(c) == [] and Q.entries(c) for c in target.cards.values())


def test_on_a_standing_target_nothing_is_made(monkeypatch):
    monkeypatch.delenv(EPHEMERAL_ENV, raising=False)
    target = Target()
    assert make(target, S.QUANTUM, S.TEMPLATES) == {} and target.calls == []


def test_two_probes_that_ask_at_once_share_one_filling(torn_down):
    target = Target()

    async def both():
        return await asyncio.gather(*[S.make_rows((S.QUANTUM,), target.rpc, lambda b: b, target) for _ in range(2)])
    assert asyncio.run(both()) == [{}, {}]
    assert target.calls.count("theprotocol_createAgent") == 6


def test_a_refused_card_is_said_and_stands_on_the_row_that_is_not_measured(torn_down):
    target = Target(refuse_card=3)
    notes = make(target, S.QUANTUM)
    assert "agent 3" in notes[S.QUANTUM] and "HTTP 422" in notes[S.QUANTUM]
    rows = {FH.PREFIX + "discoverQuantumAgents": {"skip_reason": "NOT MEASURED: empty"},
            FH.PREFIX + "listWorkflowTemplates": {"skip_reason": "NOT MEASURED: empty"}}
    S.say_why(rows, FH.PREFIX, notes)
    assert "could not make rows" in rows[FH.PREFIX + "discoverQuantumAgents"]["skip_reason"]
    assert rows[FH.PREFIX + "listWorkflowTemplates"]["skip_reason"] == "NOT MEASURED: empty"


@pytest.mark.parametrize("staged,seller,template_id,says", [
    ((True, ""), {"agent_jwt": "a", "access_token": "d"}, "tpl-1", None),
    ((False, "no statement"), {}, "", "states 'sandbox'"),
    ((True, ""), {"why": "no funds"}, "", "reputation bond could be made (no funds)"),
    ((True, ""), {"agent_jwt": "a", "access_token": "d"}, "", "could not be made and published"),
], ids=["made", "not-a-sandbox", "no-seller", "not-published"])
def test_the_public_template_is_made_or_it_is_said_why(torn_down, monkeypatch, staged, seller, template_id, says):
    made: List[str] = []

    async def sandbox(*_a):
        return staged

    async def bonded(*_a):
        return seller

    async def publish(rpc, parse, bag, outcomes, who, slug):
        made.append(slug)
        return template_id, ""
    monkeypatch.setattr(S.templates, "_sandbox", sandbox)
    monkeypatch.setattr(S.templates, "_bonded_seller", bonded)
    monkeypatch.setattr(S.templates, "_create_and_publish", publish)
    notes = make(Target(), S.TEMPLATES)
    if says is None:
        assert notes == {} and len(made) == 1
    else:
        assert says in notes[S.TEMPLATES]


@pytest.mark.parametrize("lifecycle,module,runner,asked", [
    (LC.lifecycle_filter_honesty, FH, "run_filters", (S.QUANTUM, S.TEMPLATES)),
    (LC.lifecycle_pagination_partition, PP, "run_paged", (S.QUANTUM, S.FIAT)),
], ids=["filter", "pages"])
def test_each_probe_has_its_rows_before_it_asks(monkeypatch, lifecycle, module, runner, asked):
    order: List[Any] = []

    async def make_rows(tools, rpc, parse, bag):
        order.append(("made", tuple(tools)))
        return {}

    async def probe(*_a, **_k):
        order.append("probed")
    monkeypatch.setattr(S, "make_rows", make_rows)
    monkeypatch.setattr(module, runner, probe)
    asyncio.run(lifecycle(None, None, SimpleNamespace(rpc_raw=None), {}))
    assert order[:2] == [("made", asked), "probed"], order


# ── the filter rows of lists only one lifecycle has rows in (getFundsHolds, getCollusionRings) ──────────────────────
RINGS = "theprotocol_getCollusionRings"
ROW = FH.PREFIX + "getCollusionRings"


def raw_list(rows_unfiltered: int, rows_filtered: int = 0, asked: List[str] = None, meanwhile=None):
    """The raw JSON-RPC transport: a list with `rows_unfiltered` rows; a value that matches nothing gets `rows_filtered`."""
    async def raw(body, path, jwt, timeout):
        args = json.loads(body)["params"]["arguments"]
        if asked is not None:
            asked.append(path)
        filtered = any(str(v).startswith(("zz-mcp-filter-", "did:theprotocol:")) for v in args.values())   # nonce_for
        if meanwhile:
            meanwhile()
        rows = [{"id": i} for i in range(rows_filtered if filtered else rows_unfiltered)]
        return "200", {"result": {"structuredContent": {"items": rows}}}, 0
    return raw


def own(raw, outcomes):
    asyncio.run(S.measure_own_filter(RINGS, SimpleNamespace(rpc_raw=raw, developer_jwt="j"), outcomes, "here"))
    return outcomes


def standing(healthy, skip_reason=None, **more):
    return {ROW: {"healthy": healthy, "skip_reason": skip_reason, **more}}


def test_the_filter_probe_has_a_target_for_both_lists():
    tools = {t[0] for t in FH.default_targets()}
    assert {RINGS, "theprotocol_getFundsHolds"} <= tools


def test_a_list_the_run_has_rows_in_gets_its_filter_row_and_the_mark():
    asked: List[str] = []
    row = own(raw_list(1, asked=asked), standing(False, "NOT MEASURED: empty"))[ROW]
    assert row["healthy"] is True and row["skip_reason"] is None and row["measured_in"] == "here"
    assert set(asked) == {"/mcp/admin/rpc"}


@pytest.mark.parametrize("before", [standing(False, "NOT MEASURED: empty"), standing(False), {}],
                         ids=["not-measured", "a-fault", "nothing"])
def test_an_empty_list_leaves_what_stands(before):
    after = own(raw_list(0), copy.deepcopy(before))
    assert after == before


def test_a_fault_the_pass_found_is_not_painted_over():
    after = own(raw_list(1), standing(False))
    assert after[ROW]["healthy"] is False and "measured_in" not in after[ROW]


def test_a_probe_that_breaks_costs_the_caller_nothing():
    async def broken(*_a, **_k):
        raise RuntimeError("transport")
    before = standing(False, "NOT MEASURED: empty")
    assert own(broken, copy.deepcopy(before)) == before


def sweep(raw, outcomes):
    todo = [t for t in FH.default_targets() if t[0] == RINGS]
    asyncio.run(FH.run_filters(raw, SimpleNamespace(developer_jwt="j"), outcomes, LC._make_outcome, todo=todo))
    return outcomes


def test_the_pass_over_every_list_leaves_a_row_already_measured_and_does_not_ask():
    asked: List[str] = []
    before = standing(True, measured_in="here")
    assert sweep(raw_list(0, asked=asked), copy.deepcopy(before)) == before and asked == []


@pytest.mark.parametrize("rows,filtered,kept", [(0, 0, True), (1, 0, True), (1, 1, False)],
                         ids=["found-it-empty", "also-healthy", "found-a-fault"])
def test_a_row_measured_while_the_pass_was_asking(rows, filtered, kept):
    outcomes: Dict[str, dict] = {}
    mine = standing(True, measured_in="here")[ROW]
    sweep(raw_list(rows, filtered, meanwhile=lambda: outcomes.__setitem__(ROW, dict(mine))), outcomes)
    assert (outcomes[ROW].get("measured_in") == "here") is kept
    if not kept:
        assert outcomes[ROW]["healthy"] is False and "dropped" in outcomes[ROW]["fail_reason"]


def test_the_ring_row_asks_its_filter_row_once_its_ring_is_there(monkeypatch):
    from agentvault_registry.api_tests.contracts import earned_ad_reads as R
    from agentvault_registry.api_tests.contracts import earned_ad_reads_net as N
    reads = N.FEDERATION + N.WORKERS + N.EVENTS
    read = next(r for r in reads if r.tool == "getCollusionRings")
    assert read.own_filter is True and [r.tool for r in reads if r.own_filter] == ["getCollusionRings"]
    order: List[str] = []

    async def subject(_ctx):
        order.append("ring")

    async def second(_ctx):
        return {"n": 1, "mine": None}

    async def effect(*_a, **_k):
        return False, {}

    async def effect_ok(*_a, **_k):
        return True, {"rings": [{}], "total_returned": 1, "filters_applied": {"limit": 50}}

    async def measure(tool, _bag, _outcomes, _where):
        order.append(tool)
    monkeypatch.setattr(S, "measure_own_filter", measure)
    row = dataclasses.replace(read, subject=subject, second=second)
    for answer, want in ((effect_ok, ["ring", RINGS]), (effect, ["ring"])):
        order.clear()
        monkeypatch.setattr(R, "effect", answer)
        asyncio.run(R.run_read(row, R.Ctx(None, None, SimpleNamespace()), {}))
        assert order == want


# ── the administrator's list of purchases ──────────────────────────────────────────────────────────────────────────
class Shop(Target):
    """The checkout route: an unknown provider ends the purchase with 503 and names it."""

    def __init__(self, answer=("503", '{"detail": "Provider \'phase-none\' not enabled on this registry."}')):
        super().__init__()
        self.answer, self.bought = answer, []

    async def http_in_target(self, method, path, body=None, headers=None):
        self.bought.append((method, path, json.loads(body)))
        return self.answer

    async def rpc_admin(self, tool, args, jwt=None, timeout=30):
        assert args["endpoint"] == "/api/v1/auth/registration-config", args
        return True, {"status_code": 200, "response": {"tos_version": "v9"}}, "200"


def buy(shop: Shop) -> Dict[str, str]:
    bag = shop
    bag.developer_jwt = "admin-jwt"
    return asyncio.run(S.make_rows((S.FIAT,), shop.rpc, lambda body: body, bag))


def test_on_a_torn_down_target_six_purchases_end_before_any_payment_provider(torn_down):
    shop = Shop()
    assert buy(shop) == {}
    assert [(m, p) for m, p, _b in shop.bought] == [("POST", "/api/v1/fiat/checkout-session")] * 6
    assert {b["provider"] for _m, _p, b in shop.bought} == {"phase-none"}
    assert len({b["customer_email"] for _m, _p, b in shop.bought}) == 6
    assert all(b["tos_version"] == "v9" and b["tos_accepted"] is True and "agent_did" not in b for _m, _p, b in shop.bought)


@pytest.mark.parametrize("answer", [("200", '{"checkout_url": "https://pay.example.com"}'),
                                    ("503", '{"detail": "federated registry without routed fiat"}'), ("", "")],
                         ids=["a-session", "another-503", "no-answer"])
def test_anything_but_that_ending_stops_at_the_first_purchase_and_is_said(torn_down, answer):
    shop = Shop(answer)
    notes = buy(shop)
    assert "checkout 1" in notes[S.FIAT] and len(shop.bought) == 1


def test_on_a_standing_target_nothing_is_bought(monkeypatch):
    monkeypatch.delenv(EPHEMERAL_ENV, raising=False)
    shop = Shop()
    assert buy(shop) == {} and shop.bought == []


def test_a_flow_without_an_anonymous_transport_says_so(torn_down):
    assert "anonymous transport" in make(Target(), S.FIAT)[S.FIAT]


def test_the_route_ends_an_unknown_provider_before_it_asks_one():
    """The ground the seed stands on, read from the product: FAILED is written and 503 raised before create_session."""
    import inspect

    from agentvault_registry.routers import fiat_onramp
    source = inspect.getsource(fiat_onramp.create_checkout)
    dispatch = source.index("psp = get_provider(provider_name)")
    ended = source.index('failure_reason = f"provider_disabled: {provider_name}"', dispatch)
    refusal = source.index("status.HTTP_503_SERVICE_UNAVAILABLE", ended)
    assert dispatch < ended < refusal < source.index("psp.", dispatch)


def test_why_a_list_is_empty_reaches_the_page_row_of_an_administrators_list_too(monkeypatch):
    async def make_rows(*_a, **_k):
        return {S.FIAT: "checkout 1 was not ended", S.QUANTUM: "no agent"}

    async def run_paged(_rpc, _parse, _bag, outcomes, todo, *_a):
        for tool, _tier, _args in todo:
            outcomes[PP.PREFIX + tool.replace("theprotocol_", "")] = {"skip_reason": "NOT MEASURED: 0 row(s)"}

    async def raw(*_a, **_k):
        raise AssertionError("the probe is replaced")
    monkeypatch.setattr(S, "make_rows", make_rows)
    monkeypatch.setattr(PP, "run_paged", run_paged)
    outcomes: Dict[str, dict] = {}
    asyncio.run(LC.lifecycle_pagination_partition(None, None, SimpleNamespace(rpc_raw=raw), outcomes))
    assert "checkout 1 was not ended" in outcomes[PP.PREFIX + "getAdminFiatPurchases"]["skip_reason"]
    assert "no agent" in outcomes[PP.PREFIX + "discoverQuantumAgents"]["skip_reason"]
