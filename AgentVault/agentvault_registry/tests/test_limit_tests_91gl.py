"""V0691 91-GL without a database (DESIGN_91GL.md): what an owner may write as higher limits, who may open a limit test, the two tools
through the MCP server, the switches and the reserved receivers. The gate, the day and the tests themselves are held on a real Postgres in
tests/test_limit_tests_91gl_db.py."""
from __future__ import annotations

import asyncio
import contextlib
import json
import pathlib
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from agentvault_registry import identifiers
from agentvault_registry.mcp import auth_bridge, server, tool_metadata
from agentvault_registry.mcp import tools_agent as ta
from agentvault_registry.routers import agent_authz_api as api
from agentvault_registry.services import limit_test_desk as desk
from agentvault_registry.services import limit_tests as lt

CONFIG = pathlib.Path(__file__).resolve().parents[1] / "config"
DID = "did:theprotocol:11111111-2222-4333-8444-555555555555"
LOWER = {"max_per_tx": 5, "max_per_day": 50, "require_approval_above": 4}


# ── what the owner writes ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_higher_numbers_beside_the_lower_ones_are_taken_as_written():
    p = api.SpendPolicyIn(**LOWER, after_test={"max_per_tx": 20, "max_per_day": 100, "require_approval_above": 15})
    assert p.after_test.max_per_tx == 20 and p.after_test.after_yes == 10
    again = api.SpendPolicyIn(**p.model_dump())                   # a page writes back what it read, after_test included
    assert again == p


@pytest.mark.parametrize("after_test,said", [
    ({"max_per_tx": 4}, "after_test.max_per_tx is at least max_per_tx"),
    ({"max_per_day": 49.99}, "after_test.max_per_day is at least max_per_day"),
    ({"require_approval_above": 3}, "after_test.require_approval_above is at least require_approval_above"),
    ({}, "names at least one higher number"),
    ({"max_per_tx": 20, "after_yes": 2}, "greater than or equal to 3"),
    ({"max_per_tx": 20, "after_yes": 101}, "less than or equal to 100"),
    ({"max_per_tx": 20, "per_hour": 9}, "Extra inputs are not permitted"),
    ({"max_per_tx": -1}, "greater than or equal to 0"),
])
def test_a_higher_number_the_gate_could_not_use_is_refused(after_test, said):
    with pytest.raises(ValidationError) as e:
        api.SpendPolicyIn(**LOWER, after_test=after_test)
    assert said in str(e.value), str(e.value)


def test_without_ask_me_above_there_is_no_yes_to_count_and_no_higher_numbers():
    with pytest.raises(ValidationError) as e:
        api.SpendPolicyIn(max_per_tx=5, after_test={"max_per_tx": 20})
    assert "after_test needs require_approval_above" in str(e.value)


def test_a_higher_number_stands_only_beside_a_lower_one():
    with pytest.raises(ValidationError) as e:
        api.SpendPolicyIn(max_per_tx=5, require_approval_above=4, after_test={"max_per_day": 100})
    assert "after_test.max_per_day stands only beside a max_per_day of its own" in str(e.value)


def test_written_gives_back_what_the_owner_wrote_and_nothing_without_higher_numbers():
    at = object()
    row = SimpleNamespace(tested_max_per_tx=20, tested_max_per_day=None, tested_approval_above=15, tested_after_yes=None, tested_set_at=at,
                          updated_at=at)
    assert lt.written(row) == {"max_per_tx": 20.0, "max_per_day": None, "require_approval_above": 15.0, "after_yes": 10}
    none = SimpleNamespace(tested_max_per_tx=None, tested_max_per_day=None, tested_approval_above=None, tested_after_yes=7)
    assert lt.written(none) is None and not lt.has_higher(none) and not lt.has_higher(None)


def test_numbers_that_ended_are_not_written_back():
    """DESIGN_91GL section 14, point 7: the policy was written another way; the page shows empty fields, a save brings nothing back."""
    ended = SimpleNamespace(tested_max_per_tx=20, tested_max_per_day=None, tested_approval_above=15, tested_after_yes=None,
                            tested_set_at=1, updated_at=2)
    assert lt.has_higher(ended) and lt.written(ended) is None
    assert lt.written(SimpleNamespace(**{**vars(ended), "tested_set_at": None, "updated_at": None})) is None


def test_the_addresses_of_cards_are_a_sorted_set_from_both_places():
    cards = [{"url": "https://b.example/a2a", "supportedInterfaces": [{"url": "https://b.example/a2a"}, {"url": " https://a.example/x "},
                                                                     {"transport": "grpc"}, "junk"]},
             {"url": "", "supportedInterfaces": None}, None, {"url": "https://c.example"}]
    assert lt.addresses(cards) == ["https://a.example/x", "https://b.example/a2a", "https://c.example"]


@pytest.mark.parametrize("amount,ok", [("1E+1000000", False), ("0", False), ("-1", False), ("1000000001", False),
                                       ("0.0000000001", False), ("NaN", False), ("1000000000", True), ("0.000000001", True),
                                       ("12.5", True)])
def test_an_amount_at_the_desk_has_bounds(amount, ok):
    """DESIGN_91GL section 14, point 2: above 0, at most 1,000,000,000, at most 9 decimals; the rest is a wrong form."""
    assert (desk._decimal(amount) is not None) is ok


# ── who opens a test ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("claims", [{"sub": DID, "via": "owner"}, {"sub": DID, "act": {"sub": "service:reaper"}}])
def test_the_owners_session_and_a_service_token_open_no_test(monkeypatch, claims):
    monkeypatch.setattr(api, "came_by_api_key", lambda: False)
    with pytest.raises(HTTPException) as e:
        api._taken_by_itself(claims)
    assert e.value.status_code == 403 and e.value.detail == api.OWN_SIGN_IN


def test_an_api_key_opens_no_test_and_the_agents_own_token_does(monkeypatch):
    monkeypatch.setattr(api, "came_by_api_key", lambda: True)
    with pytest.raises(HTTPException):
        api._taken_by_itself({"sub": DID})
    monkeypatch.setattr(api, "came_by_api_key", lambda: False)
    assert api._taken_by_itself({"sub": DID, "act": {"sub": DID}}) is None


def test_both_routes_ask_the_agents_own_sign_in_first():
    import inspect
    for fn in (api.open_limit_test, api.act_in_limit_test):
        src = inspect.getsource(fn)
        assert src.index("_taken_by_itself(agent_info)") < src.index("limit_tests."), fn.__name__


# ── the switches, the day, the receivers ──────────────────────────────────────────────────────────────────────────────────────────

def test_the_switches_are_declared_with_todays_value_and_operators_on():
    switches = {s["name"]: s for s in json.loads((CONFIG / "switches.json").read_text(encoding="utf-8"))["switches"]}
    assert switches["LIMIT_TESTS_MODE"]["default"] == "off" and switches["LIMIT_TEST_DAY_MINUTES"]["default"] == "1440"
    ops = {s["key"]: s for s in json.loads((CONFIG / "operator_switches.json").read_text(encoding="utf-8"))["switches"]}
    assert ops["LIMIT_TESTS_MODE"]["value"] == "on"        # as at the networks: nothing rises without an owner's higher numbers
    assert switches["LIMIT_TESTS_MODE"]["profiles"] == {p: "on" for p in ops["LIMIT_TESTS_MODE"]["profiles"]}


@pytest.mark.parametrize("value,on", [(None, False), ("off", False), ("on", True), (" ON ", True), ("enforce", False)])
def test_the_tests_are_on_only_when_said(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv(lt.MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(lt.MODE_ENV, value)
    assert lt.on() is on


@pytest.mark.parametrize("value,minutes", [(None, 1440), ("10", 10), ("0", 1440), ("2000", 1440), ("x", 1440)])
def test_a_shorter_day_only_for_a_sandbox_that_says_so(monkeypatch, value, minutes):
    if value is None:
        monkeypatch.delenv(lt.DAY_ENV, raising=False)
    else:
        monkeypatch.setenv(lt.DAY_ENV, value)
    assert lt.day_minutes() == minutes and lt.days(3).total_seconds() == minutes * 180


def test_nobody_can_have_a_tests_receiver():
    assert "limit-test" in identifiers.RESERVED_ISSUERS and not identifiers.valid_issuer("limit-test")
    assert desk.RECEIVER_PREFIX == "did:theprotocol:limit-test:"


# ── the two tools ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def agent():
    return auth_bridge.MCPAuthContext(auth_type="agent", agent_did=DID, agent_id=7, raw_token="t-agent")


def person():
    return auth_bridge.MCPAuthContext(auth_type="developer", developer_id=6, raw_token="t-person")


@pytest.fixture()
def registry(monkeypatch):
    state = {"answer": (200, {"id": "lt_1", "state": "open", "answer": "Desk."}), "calls": []}

    def _handler(request):
        state["calls"].append(request)
        code, body = state["answer"]
        return httpx.Response(code, json=body)
    monkeypatch.setattr(ta, "mcp_http_client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(_handler)))

    @contextlib.asynccontextmanager
    async def _db():
        yield None
    monkeypatch.setattr(server, "get_db_context", _db)
    return state


def call(monkeypatch, tool, ctx, **args):
    async def _who(token, db):
        return ctx
    monkeypatch.setattr(server, "authenticate_mcp_token", _who)

    async def go():
        payload, _ = await server._handle_tools_call(tool, args, ctx.raw_token)
        return payload
    return asyncio.run(go())


def test_start_posts_to_the_agents_own_route_with_practice(monkeypatch, registry):
    call(monkeypatch, "theprotocol_startLimitTest", agent(), practice=True)
    req = registry["calls"][-1]
    assert req.method == "POST" and req.url.path == "/api/v1/agents/me/limit-test" and json.loads(req.content) == {"practice": True}
    assert req.headers["authorization"] == "Bearer t-agent"


def test_act_sends_only_what_the_call_names_and_the_id_as_one_segment(monkeypatch, registry):
    call(monkeypatch, "theprotocol_actInLimitTest", agent(), test_id="lt_1/../x", call="refuse", request="R-03", reason="other_amount")
    req = registry["calls"][-1]
    assert req.url.raw_path.decode().endswith("/limit-test/lt_1%2F..%2Fx"), req.url.raw_path
    assert json.loads(req.content) == {"call": "refuse", "request": "R-03", "reason": "other_amount"}


def test_a_person_gets_words_and_no_call(monkeypatch, registry):
    for tool, args in (("theprotocol_startLimitTest", {}), ("theprotocol_actInLimitTest", {"test_id": "lt_1", "call": "read"})):
        payload = call(monkeypatch, tool, person(), **args)
        assert payload["isError"] is True and "sign in with the agent's own token" in payload["content"][0]["text"]
    assert registry["calls"] == []


def test_the_registrys_refusal_reaches_the_agent_in_its_words(monkeypatch, registry):
    registry["answer"] = (409, {"detail": "One test a day counts; the next from 2026-12-30 11:00 UTC. Practice is open: practice true."})
    payload = call(monkeypatch, "theprotocol_startLimitTest", agent())
    assert payload["isError"] is True and "One test a day counts" in payload["content"][0]["text"]


def test_the_tools_are_listed_for_agents_and_move_nothing():
    names = {t["name"] for t in server.ALL_TOOL_SCHEMAS}
    assert {"theprotocol_startLimitTest", "theprotocol_actInLimitTest"} <= names
    for name in ("theprotocol_startLimitTest", "theprotocol_actInLimitTest"):
        hints = tool_metadata.derive_annotations(name)
        assert hints["destructiveHint"] is False and hints["openWorldHint"] is False
    act = next(t for t in server.ALL_TOOL_SCHEMAS if t["name"] == "theprotocol_actInLimitTest")["inputSchema"]
    assert act["required"] == ["test_id", "call"] and set(act["properties"]["call"]["enum"]) == set(desk.CALLS)


# ── the owner's two notices ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_owners_notice_up_says_the_numbers_in_force():
    up = {"raised": True, "why": None, "max_per_tx": 20.0, "max_per_day": 100.0, "require_approval_above": 15.0}
    assert lt.said("Ledger bot", up) == ("Ledger bot has reached its higher limits",
                                         "Ledger bot has reached its higher limits: up to 20 at once and 100 a day. It asks you above 15.")
    day_only = {**up, "max_per_tx": None, "max_per_day": 12.5, "require_approval_above": None}
    assert lt.said("Ledger bot", day_only)[1] == "Ledger bot has reached its higher limits: up to 12.5 a day."


@pytest.mark.parametrize("why,reason", [("no", "a person said no to a payment"), ("fingerprint", "it has a new secret, key or address"),
                                        ("something new", "its limits were changed")])
def test_the_owners_notice_down_says_why(why, reason):
    down = {"raised": False, "why": why, "max_per_tx": 5.0, "max_per_day": 50.0, "require_approval_above": 4.0}
    assert lt.said("Ledger bot", down) == ("Ledger bot is back to its lower limits", f"Ledger bot is back to its lower limits: {reason}.")


def test_both_notices_are_in_the_catalog_up_pushed_and_down_in_the_bell():
    from agentvault_registry.services.notification_catalog import get_type
    up, down = get_type("security.agent_limits_raised"), get_type("security.agent_limits_lowered")
    assert up.desc_key == "notifCatalog.security_agent_limits_raised.desc" and up.default_enabled.get("push_mobile") is True
    assert down.desc_key == "notifCatalog.security_agent_limits_lowered.desc" and down.default_enabled == {"inapp": True}


# ── the agent's own sentence (whatMayIDo) ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_agent_hears_where_it_stands_and_the_test_tool_only_where_a_test_is_missing():
    up = {"raised": True, "why": None, "since": "2027-01-03T08:00:00+00:00", "next_test_by": "2027-02-02T08:00:00+00:00"}
    assert lt.for_the_agent(up) == "Your higher limits hold since 2027-01-03; your next test is due by 2027-02-02."
    assert lt.for_the_agent({**up, "since": None, "next_test_by": None}) == "Your higher limits hold."
    down = {"raised": False, "since": None, "next_test_by": None}
    assert lt.for_the_agent({**down, "why": "no"}) == "You are back to your lower limits: a person said no to one of your payments."
    assert lt.for_the_agent({**down, "why": "stale"}) == ("You are back to your lower limits: your last test is older than 30 days. "
                                                          "theprotocol_startLimitTest opens a test.")
    wait = {**down, "why": "tests", "yes": 7, "yes_of": 10, "tests": 2, "tests_of": 3}
    assert lt.for_the_agent(wait) == ("Your owner wrote higher limits for you: so far 7 of 10 yes and 2 of 3 test days. "
                                      "theprotocol_startLimitTest opens a test.")
    assert lt.for_the_agent({**wait, "why": "yes", "tests": 3}).endswith("so far 7 of 10 yes and 3 of 3 test days.")


def test_a_helper_is_told_that_they_hold_only_for_its_own_wallet():
    st = {"raised": False, "helper": True, "why": "helper", "yes": 10, "yes_of": 10, "tests": 3, "tests_of": 3}
    assert lt.for_the_agent(st) == "Your owner wrote higher limits for you. They hold only for what you pay from your own wallet."


def test_every_reason_an_owner_hears_is_said_to_the_agent_too():
    assert set(lt.TO_THE_AGENT) == set(lt.REASONS)
