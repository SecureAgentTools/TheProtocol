"""V0686 86-AG, the first commit: the four switches of a treaty's acts, the partner's route list they open, and what an open act holds off.

  - a switch reads off for unset, empty, unknown and any other value, and moves with the next call (nothing is cached);
  - one question "may a new act start" (switch on, treaty active) and one "is an open act served" (switch on or closing, treaty active or
    draining), every cell of the matrix, for each of the four acts;
  - the partner's route list: with every switch off it is exactly the V0685 list; an act's routes join it while the switch is on or closing, a
    path that only begins like an allowed one is refused, the method is exact, and the refusal sentence stays true (it names what is open);
  - sever_due takes the counts beside the dead letters: an act with an open item, or a count that could not be read, holds the early sever off;
    the sunset still ends everything; a call without counts reads as before;
  - open_item_counts asks every act that has a counter, whatever its switch says (the switch decides only about new things), and an unreadable
    count is None.
Pure: no database (the live-grant count and the treaty step on a real Postgres are in test_treaty_acts_v0686_db.py).
RED on the base: there is no services/treaty_acts, the route list has no act routes, and sever_due takes no counts."""
import asyncio
import datetime as dt
import types

import pytest

from agentvault_registry.core import mtls_auth
from agentvault_registry.services import partner_treaty as pt
from agentvault_registry.services import treaty_acts as ta

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)
BFTD = "pframe.example.net"     # a frame of the partner root
OTD = "frame-o.example.org"     # a frame of this network
SWITCHES = ("TREATY_GUILD_MODE", "TREATY_CONTRACTS_MODE", "TREATY_A2A_MODE", "TREATY_AUDIT_GRANTS_MODE")


@pytest.fixture(autouse=True)
def _switches_unset(monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def partners(monkeypatch):
    monkeypatch.setattr(mtls_auth, "_PARTNER_TRUST_DOMAINS", frozenset({BFTD}))


def _run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------------------------------------------------
# the switches
# ---------------------------------------------------------------------------------------------------------------------

def test_there_are_four_acts_each_with_its_own_switch():
    assert ta.ACTS == ("guild", "contracts", "a2a", "audit_grants")
    assert [ta.SWITCH_ENV[a] for a in ta.ACTS] == list(SWITCHES)


@pytest.mark.parametrize("act", ta.ACTS)
def test_every_switch_reads_off_when_unset(act):
    assert ta.mode(act) == "off"


@pytest.mark.parametrize("raw", ["", " ", "OFFF", "true", "1", "yes", "enforce", "shadow", "on ish", "0"])
@pytest.mark.parametrize("act", ta.ACTS)
def test_an_empty_or_unknown_value_reads_off(monkeypatch, act, raw):
    monkeypatch.setenv(ta.SWITCH_ENV[act], raw)
    assert ta.mode(act) == "off"


@pytest.mark.parametrize("raw, want", [("on", "on"), ("ON", "on"), (" On ", "on"), ("closing", "closing"), ("Closing", "closing"),
                                       ("off", "off"), ("OFF", "off")])
def test_a_value_is_read_without_case_or_edge_spaces(monkeypatch, raw, want):
    monkeypatch.setenv("TREATY_GUILD_MODE", raw)
    assert ta.mode("guild") == want


def test_a_switch_moves_the_next_call_and_does_not_move_the_others(monkeypatch):
    monkeypatch.setenv("TREATY_A2A_MODE", "on")
    assert ta.mode("a2a") == "on"
    assert [ta.mode(a) for a in ("guild", "contracts", "audit_grants")] == ["off", "off", "off"]
    monkeypatch.setenv("TREATY_A2A_MODE", "closing")
    assert ta.mode("a2a") == "closing"
    monkeypatch.delenv("TREATY_A2A_MODE")
    assert ta.mode("a2a") == "off"


def test_an_unknown_act_reads_off_and_is_never_started_or_served(monkeypatch):
    for name in SWITCHES:
        monkeypatch.setenv(name, "on")
    assert ta.mode("barter") == "off"
    assert ta.may_start("barter", "active") is False and ta.is_served("barter", "active") is False


# ---------------------------------------------------------------------------------------------------------------------
# the two questions: every cell
# ---------------------------------------------------------------------------------------------------------------------

STATES = ("active", "draining", "severed", None, "", "partner", "revoked")
START = {("on", "active")}
SERVED = {(m, s) for m in ("on", "closing") for s in ("active", "draining")}


@pytest.mark.parametrize("act", ta.ACTS)
@pytest.mark.parametrize("mode", ["off", "closing", "on"])
@pytest.mark.parametrize("state", STATES)
def test_may_start_is_only_a_switch_on_and_an_active_treaty(monkeypatch, act, mode, state):
    monkeypatch.setenv(ta.SWITCH_ENV[act], mode)
    assert ta.may_start(act, state) is ((mode, state) in START)


@pytest.mark.parametrize("act", ta.ACTS)
@pytest.mark.parametrize("mode", ["off", "closing", "on"])
@pytest.mark.parametrize("state", STATES)
def test_is_served_is_a_switch_on_or_closing_and_a_treaty_active_or_draining(monkeypatch, act, mode, state):
    monkeypatch.setenv(ta.SWITCH_ENV[act], mode)
    assert ta.is_served(act, state) is ((mode, state) in SERVED)


def test_a_switch_belongs_to_its_act_only(monkeypatch):
    monkeypatch.setenv("TREATY_GUILD_MODE", "on")
    assert ta.may_start("guild", "active") and ta.is_served("guild", "draining")
    for other in ("contracts", "a2a", "audit_grants"):
        assert not ta.may_start(other, "active") and not ta.is_served(other, "active"), other


def test_a_frames_verdict_stands_for_the_treaty_state():
    assert ta.state_of_verdict("partner") == "active" and ta.state_of_verdict(" Partner ") == "active"
    assert ta.state_of_verdict("draining") == "draining"
    assert [ta.state_of_verdict(v) for v in ("revoked", "licensed", "", None)] == [None] * 4


# ---------------------------------------------------------------------------------------------------------------------
# the partner's route list
# ---------------------------------------------------------------------------------------------------------------------

AUDIT = ("POST", "/api/v1/federation/audit-read")


def _refused(method, path):
    return mtls_auth.treaty_scope_refusal_for_td(BFTD, method, path)


def test_with_every_switch_off_the_list_is_exactly_the_v0685_list(partners):
    assert mtls_auth.PARTNER_FEDERATION_ROUTES == frozenset({
        ("GET", "/.well-known/registry-card.json"), ("GET", "/.well-known/registry-jwks.json"),
        ("GET", "/api/v1/federation/licence/own"), ("GET", "/api/v1/federation/licence/list"),
        ("GET", "/api/v1/federation/licence/root-list"), ("GET", "/api/v1/federation/fx/ledger"),
        ("GET", "/api/v1/federation/registry-card/icon")})
    assert isinstance(_refused(*AUDIT), mtls_auth.TreatyScopeRefusal)
    assert _refused("GET", "/api/v1/federation/licence/own") is None
    assert ta.open_acts() == ()


@pytest.mark.parametrize("mode", ["on", "closing"])
def test_an_acts_route_joins_the_list_while_its_switch_is_on_or_closing(partners, monkeypatch, mode):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", mode)
    assert _refused(*AUDIT) is None
    assert _refused("POST", "/api/v1/federation/audit-read/") is None      # a trailing slash is the same route
    assert _refused("POST", "/api/v1/federation/audit-read?x=1") is None   # a query is not part of the route
    assert ta.route_act(*AUDIT) == "audit_grants"


def test_an_act_that_is_off_keeps_its_routes_off_the_list_whatever_the_others_say(partners, monkeypatch):
    for name in ("TREATY_GUILD_MODE", "TREATY_CONTRACTS_MODE", "TREATY_A2A_MODE"):
        monkeypatch.setenv(name, "on")
    assert isinstance(_refused(*AUDIT), mtls_auth.TreatyScopeRefusal)
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "off")
    assert isinstance(_refused(*AUDIT), mtls_auth.TreatyScopeRefusal)


def test_route_act_names_the_act_and_drops_a_query_and_a_trailing_slash(monkeypatch):
    assert ta.route_act("POST", "/api/v1/federation/audit-read") is None            # the switch is off
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    for path in ("/api/v1/federation/audit-read", "/api/v1/federation/audit-read/", "/api/v1/federation/audit-read?x=1",
                 "/api/v1/federation/audit-read/?x=1&y=/z", "api/v1/federation/audit-read"):
        assert ta.route_act("post", path) == "audit_grants", path
    assert ta.route_act("POST", "/api/v1/federation/audit-read/more") is None
    assert ta.route_act(None, None) is None


@pytest.mark.parametrize("path", [
    "/api/v1/federation/audit-read/extra",
    "/api/v1/federation/audit-readx",
    "/api/v1/federation/audit-reads",
    "/api/v1/federation/audit-read/../agent-cards",
    "/api/v1/federation/audit",
    "/x/api/v1/federation/audit-read",
    "/api/v1/federation",
    "/api/v1/federation/",
    "/",
])
def test_a_path_that_only_begins_like_an_allowed_one_is_refused(partners, monkeypatch, path):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    assert isinstance(_refused("POST", path), mtls_auth.TreatyScopeRefusal), path


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", ""])
def test_the_method_of_an_acts_route_is_exact(partners, monkeypatch, method):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    assert isinstance(_refused(method, "/api/v1/federation/audit-read"), mtls_auth.TreatyScopeRefusal), method


def test_an_acts_route_never_loosens_the_old_list(partners, monkeypatch):
    for name in SWITCHES:
        monkeypatch.setenv(name, "on")
    for method, path in (("POST", "/api/v1/federation/licence/list"), ("GET", "/api/v1/federation/agent-cards"),
                         ("POST", "/api/v1/teg/fx/route-hop"), ("PUT", "/api/v1/federation/fx/ledger")):
        assert isinstance(_refused(method, path), mtls_auth.TreatyScopeRefusal), (method, path)


def test_a_caller_of_this_network_is_never_fenced_by_an_acts_route_list(partners, monkeypatch):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    assert mtls_auth.treaty_scope_refusal_for_td(OTD, "DELETE", "/anything") is None


def test_the_refusal_sentence_is_the_old_one_with_every_switch_off_and_names_what_is_open_otherwise(partners, monkeypatch):
    r = _refused("GET", "/api/v1/federation/agent-cards")
    assert r.status_code == 403
    assert r.detail == (f"{BFTD} is a frame of a partner root: on this registry's federation lane a partner reaches only the licence "
                        "reads, the registry card and its picture, and the FX ledger read, not GET /api/v1/federation/agent-cards")
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "closing")
    r = _refused("GET", "/api/v1/federation/agent-cards")
    assert "audit grants" in r.detail and "licence reads" in r.detail and r.detail.endswith("not GET /api/v1/federation/agent-cards")
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "off")
    assert "audit grants" not in _refused("GET", "/api/v1/federation/agent-cards").detail


@pytest.mark.parametrize("act_env", ["TREATY_A2A_MODE"])
def test_an_act_whose_switch_is_on_but_that_has_no_route_yet_is_not_named_as_something_a_partner_may_call(partners, monkeypatch, act_env):
    monkeypatch.setitem(ta.ACT_ROUTES, ta.A2A, ())         # 92-CN point 7 gave the act its first route: held here without it
    monkeypatch.setenv(act_env, "on")
    assert ta.scope_sentence() == "the licence reads, the registry card and its picture, and the FX ledger read"
    assert "Guild" not in _refused("GET", "/api/v1/federation/agent-cards").detail
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    assert ta.scope_sentence().endswith("and the routes of audit grants")           # the act that has a route is still named


CONTRACT_ROUTES = (("GET", "/api/v1/federation/contract-courier"), ("GET", "/api/v1/federation/contract-digest"),
                   ("GET", "/api/v1/federation/contracts-for-peer"), ("POST", "/api/v1/federation/contract-command"))


def test_the_contracts_act_opens_the_four_calls_the_two_registries_of_a_contract_make_and_no_other(monkeypatch):
    """V0688 87-TC: the four federation routes of a contract (routers/contract_federation) are the contracts act's; the contract's own routes for
    people and agents, and the other acts' routes, are not."""
    assert ta.ACT_ROUTES[ta.CONTRACTS] == CONTRACT_ROUTES
    for mode in ("off", ""):
        monkeypatch.setenv("TREATY_CONTRACTS_MODE", mode)
        assert [ta.route_act(m, p) for m, p in CONTRACT_ROUTES] == [None] * 4, mode
    for mode in ("on", "closing"):
        monkeypatch.setenv("TREATY_CONTRACTS_MODE", mode)
        assert [ta.route_act(m, p) for m, p in CONTRACT_ROUTES] == ["contracts"] * 4, mode
        assert ta.route_act("GET", "/api/v1/federation/contract-courier/") == "contracts", "a trailing slash is dropped"
        assert ta.route_act("POST", "/api/v1/federation/contract-courier") is None, "the method is exact"
        assert ta.route_act("GET", "/api/v1/federation/contract-command") is None
        assert ta.route_act("GET", "/api/v1/federation/contract-digestive") is None, "a path that only begins like an allowed one is refused"
        assert ta.route_act("GET", "/api/v1/contracts/v2") is None and ta.route_act("POST", "/api/v1/contracts/v2/ctr_1/accept") is None
        assert ta.route_act("GET", "/api/v1/federation/guild/board") is None, "another act's route stays that act's"


def test_a_partner_reads_that_contracts_are_open_once_the_switch_is_on_or_closing(partners, monkeypatch):
    for mode, named in (("off", False), ("closing", True), ("on", True)):
        monkeypatch.setenv("TREATY_CONTRACTS_MODE", mode)
        assert ta.scope_sentence().endswith("and the routes of contracts") is named, mode
        assert ("contracts" in _refused("GET", "/api/v1/federation/agent-cards").detail) is named, mode


def test_the_contracts_counter_is_the_function_the_reservations_export():
    from agentvault_registry.services import cross_root_reservations as crr
    dotted = ta.OPEN_ITEM_COUNTERS[ta.CONTRACTS]
    module, _, attr = dotted.partition(":")
    assert module == "agentvault_registry.services.cross_root_reservations" and callable(getattr(crr, attr))
    assert ta._resolve(dotted) is crr.count_open_contracts


def test_each_acts_counter_asks_for_its_own_act(monkeypatch):
    """The counters are three thin functions over one `count_open`: each must name its own act, or a partner's open contracts are read as open
    Guild orders (and the end of a treaty waits on the wrong list)."""
    from agentvault_registry.services import cross_root_reservations as crr
    asked = []

    async def fake_count_open(db, frames, act):
        asked.append((tuple(frames), act))
        return 7
    monkeypatch.setattr(crr, "count_open", fake_count_open)
    for act, fn in ((ta.GUILD, crr.count_open_guild), (ta.A2A, crr.count_open_a2a), (ta.CONTRACTS, crr.count_open_contracts)):
        asked.clear()
        assert asyncio.run(fn(object(), ["frame.one"])) == 7
        assert asked == [(("frame.one",), act)], act


def test_every_acts_routes_are_whole_path_patterns_with_an_upper_case_method():
    for act in ta.ACTS:
        for method, pattern in ta.ACT_ROUTES[act]:
            assert method == method.upper() and pattern.startswith("/") and not pattern.endswith("/"), (act, method, pattern)


# ---------------------------------------------------------------------------------------------------------------------
# the early sever
# ---------------------------------------------------------------------------------------------------------------------

def _drain(age, sunset):
    return types.SimpleNamespace(drain_started_at=NOW - dt.timedelta(seconds=age), drain_sunset_seconds=sunset, withdrawn_at=None,
                                 severed_at=None)


EARLY = "no open FX dead letter names the partner root"
EARLY_ALL = "no open FX dead letter and no open act item names the partner root"


def test_a_call_without_counts_reads_as_before():
    assert pt.sever_due(_drain(600, 3600), open_dead_letters=0, now=NOW) == EARLY
    assert pt.sever_due(_drain(600, 3600), open_dead_letters=0, open_items=None, now=NOW) == EARLY
    assert pt.sever_due(_drain(600, 3600), open_dead_letters=0, open_items={}, now=NOW) == EARLY
    assert pt.sever_due(_drain(599, 3600), open_dead_letters=0, open_items={}, now=NOW) is None


def test_an_open_item_holds_the_early_sever_off_and_a_zero_count_does_not(monkeypatch):
    assert pt.sever_due(_drain(600, 3600), open_dead_letters=0, open_items={"audit_grants": 1}, now=NOW) is None
    assert pt.sever_due(_drain(600, 3600), open_dead_letters=0, open_items={"audit_grants": 7}, now=NOW) is None
    assert pt.sever_due(_drain(600, 3600), open_dead_letters=0, open_items={"audit_grants": 0}, now=NOW) == EARLY_ALL


def test_one_act_with_an_open_item_holds_it_off_whatever_the_others_count():
    items = {"guild": 0, "contracts": 0, "a2a": 3, "audit_grants": 0}
    assert pt.sever_due(_drain(900, 3600), open_dead_letters=0, open_items=items, now=NOW) is None
    assert pt.sever_due(_drain(900, 3600), open_dead_letters=0, open_items={**items, "a2a": 0}, now=NOW) == EARLY_ALL


def test_an_unreadable_count_never_severs_early():
    assert pt.sever_due(_drain(900, 3600), open_dead_letters=0, open_items={"audit_grants": None}, now=NOW) is None
    assert pt.sever_due(_drain(900, 3600), open_dead_letters=0, open_items={"audit_grants": 0, "a2a": None}, now=NOW) is None


def test_an_open_dead_letter_still_holds_it_off_beside_zero_open_items():
    assert pt.sever_due(_drain(900, 3600), open_dead_letters=2, open_items={"audit_grants": 0}, now=NOW) is None
    assert pt.sever_due(_drain(900, 3600), open_dead_letters=None, open_items={"audit_grants": 0}, now=NOW) is None


def test_the_sunset_ends_everything_whatever_is_open_and_whatever_could_not_be_read():
    items = {"audit_grants": 9, "a2a": None}
    assert pt.sever_due(_drain(3600, 3600), open_dead_letters=5, open_items=items, now=NOW) == "the drain's sunset of 3600 s has passed"
    assert pt.sever_due(_drain(0, 0), open_dead_letters=5, open_items=items, now=NOW) == "the emergency withdrawal severs at once"
    assert pt.sever_due(_drain(3599, 3600), open_dead_letters=5, open_items=items, now=NOW) is None


def test_the_early_sever_still_waits_for_the_settle_time_with_nothing_open():
    assert pt.sever_due(_drain(599, 3600), open_dead_letters=0, open_items={"audit_grants": 0}, now=NOW) is None
    assert pt.sever_due(_drain(600, 3600), open_dead_letters=0, open_items={"audit_grants": 0}, now=NOW) == EARLY_ALL


def test_a_treaty_that_is_not_draining_never_severs():
    active = types.SimpleNamespace(drain_started_at=None, drain_sunset_seconds=None, withdrawn_at=None, severed_at=None)
    assert pt.sever_due(active, open_dead_letters=0, open_items={"audit_grants": 0}, now=NOW) is None


# ---------------------------------------------------------------------------------------------------------------------
# the counts
# ---------------------------------------------------------------------------------------------------------------------

def _counters(monkeypatch, table):
    """Make open_item_counts ask the acts of `table` ({act: async fn}) and no other."""
    calls = []
    monkeypatch.setattr(ta, "OPEN_ITEM_COUNTERS", {act: ta.OPEN_ITEM_COUNTERS[act] for act in table})

    def resolve(dotted):
        act = next(a for a, d in ta.OPEN_ITEM_COUNTERS.items() if d == dotted)

        async def run(db, frames):
            calls.append((act, db, frames))
            return await table[act](db, frames)
        return run
    monkeypatch.setattr(ta, "_resolve", resolve)
    return calls


def test_every_act_with_a_counter_is_asked_when_no_switch_is_set(monkeypatch):
    async def two(db, frames):
        return 2
    calls = _counters(monkeypatch, {"audit_grants": two})
    for name in ta.SWITCH_ENV.values():
        monkeypatch.delenv(name, raising=False)
    assert _run(ta.open_item_counts(object(), {BFTD})) == {"audit_grants": 2}
    assert [c[0] for c in calls] == ["audit_grants"]


@pytest.mark.parametrize("mode", ["on", "closing", "off", "", "weird"])
def test_an_act_is_asked_with_the_roots_frames_whatever_its_switch_says(monkeypatch, mode):
    async def three(db, frames):
        return 3
    calls = _counters(monkeypatch, {"audit_grants": three})
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", mode)
    db = object()
    assert _run(ta.open_item_counts(db, [BFTD, BFTD, "other.example.net"])) == {"audit_grants": 3}
    assert calls == [("audit_grants", db, frozenset({BFTD, "other.example.net"}))]


@pytest.mark.parametrize("answer", ["many", -1, None, 2.5, True])
def test_an_answer_that_is_no_count_reads_as_unreadable(monkeypatch, answer):
    async def odd(db, frames):
        return answer
    _counters(monkeypatch, {"audit_grants": odd})
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    assert _run(ta.open_item_counts(object(), {BFTD})) == {"audit_grants": None}


def test_a_counter_that_raises_reads_as_unreadable_and_is_logged(monkeypatch, caplog):
    async def broken(db, frames):
        raise RuntimeError("the database went away")
    _counters(monkeypatch, {"audit_grants": broken})
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "closing")
    with caplog.at_level("WARNING"):
        assert _run(ta.open_item_counts(object(), {BFTD})) == {"audit_grants": None}
    assert any("audit grants" in r.getMessage() and "RuntimeError" in r.getMessage() for r in caplog.records)


def test_a_step_whose_counts_raise_holds_the_sever_off_through_the_unreadable_marker():
    """treaty_step's own guard (the marker the early sever reads): see test_treaty_acts_v0686_db.py for the step; here the marker's meaning."""
    items = {"unreadable": None}
    assert pt.sever_due(_drain(900, 3600), open_dead_letters=0, open_items=items, now=NOW) is None
    assert pt.sever_due(_drain(900, 3600), open_dead_letters=0, open_items={}, now=NOW) == EARLY


def test_a_zero_is_a_count_not_unreadable(monkeypatch):
    async def none_open(db, frames):
        return 0
    _counters(monkeypatch, {"audit_grants": none_open})
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    assert _run(ta.open_item_counts(object(), {BFTD})) == {"audit_grants": 0}


def test_the_audit_counter_is_the_function_audit_grants_exports():
    from agentvault_registry.services import audit_grants
    dotted = ta.OPEN_ITEM_COUNTERS[ta.AUDIT_GRANTS]
    module, _, attr = dotted.partition(":")
    assert module == "agentvault_registry.services.audit_grants" and callable(getattr(audit_grants, attr))
    assert ta._resolve(dotted) is audit_grants.count_live_for_frames
