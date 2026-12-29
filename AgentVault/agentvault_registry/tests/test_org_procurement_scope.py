"""Batch B P1, order O3 (session-code, 2026-11-20; design sessionlogs2026/DESIGN_2026-11-20_B_ORG_COMMISSIONING.md): the
organization's existing procurement limit, scoped to an agent and to a day.

Pure and stubbed here: the resolver (org_policy.procurement_cap, procurement_day_limit), the settings validation and
catalog, the choke point's queries (org_treasury._procurement_cap_or_raise) and the post route's order. The store halves
(a real settings row, real orders, two posts racing) run on a real Postgres in test_org_procurement_scope_db.py.
"""
from __future__ import annotations

import types
from decimal import Decimal

import pytest

from agentvault_registry.services import org_policy as P
from agentvault_registry.services import org_treasury as ot

AGENT = "did:theprotocol:eu.test:7f0c1d2e-0000-4000-8000-000000000001"
OTHER_AGENT = "did:theprotocol:eu.test:7f0c1d2e-0000-4000-8000-000000000002"
TREASURY = "did:theprotocol:orgtreasury-procure-0001"


# ─────────────────────────────── the resolver ───────────────────────────────

def test_an_agents_own_key_binds_it():
    s = {"procurement_limits": {AGENT: "5"}, "procurement_limit_default": "50"}
    assert P.procurement_cap(s, None, agent_did=AGENT) == Decimal("5")


def test_an_agent_without_a_key_takes_the_default():
    s = {"procurement_limits": {AGENT: "5"}, "procurement_limit_default": "50"}
    assert P.procurement_cap(s, None, agent_did=OTHER_AGENT) == Decimal("50")


def test_an_agents_key_of_zero_exempts_it_from_the_default_as_a_members_does():
    s = {"procurement_limits": {AGENT: "0", "7": "0"}, "procurement_limit_default": "50"}
    assert P.procurement_cap(s, None, agent_did=AGENT) is None
    assert P.procurement_cap(s, 7) is None


def test_a_members_key_never_binds_an_agent_and_an_agents_key_never_binds_a_member():
    s = {"procurement_limits": {"7": "3", AGENT: "5"}}
    assert P.procurement_cap(s, 7) == Decimal("3")
    assert P.procurement_cap(s, 8) is None
    assert P.procurement_cap(s, None, agent_did=OTHER_AGENT) is None
    assert P.procurement_cap(s, 7, agent_did=AGENT) == Decimal("5")      # the agent acts: its key, not a member's


def test_control_members_resolve_exactly_as_before():
    s = {"procurement_limits": {"7": "3", "9": "0"}, "procurement_limit_default": "10"}
    assert P.procurement_cap(s, 7) == Decimal("3")
    assert P.procurement_cap(s, 9) is None
    assert P.procurement_cap(s, 8) == Decimal("10")
    assert P.procurement_cap({}, 7) is None
    assert P.procurement_cap(None, 7) is None


@pytest.mark.parametrize("value, want", [
    ("100", Decimal("100")), (250, Decimal("250")), ("2.5", Decimal("2.5")),
    ("0", None), (0, None), ("", None), (None, None), ("x", None), (True, None), ("-5", None),
])
def test_the_day_limit_reads_a_positive_decimal_or_none(value, want):
    s = {} if value is None else {"procurement_limit_day": value}
    assert P.procurement_day_limit(s) == want


# ─────────────────────────────── the settings ───────────────────────────────

def test_the_settings_take_an_agents_did_as_a_key_beside_a_members_id():
    ok, err = P.validate_org_settings_patch({"procurement_limits": {AGENT: "5", "7": "3"}})
    assert ok, err


@pytest.mark.parametrize("key", ["abc", "did:theprotocol:has space", "did:" + "x" * 200, "", "-7"])
def test_a_key_that_names_neither_a_member_nor_an_agent_is_refused(key):
    ok, err = P.validate_org_settings_patch({"procurement_limits": {key: "5"}})
    assert not ok
    assert "developer id" in err and "agent's DID" in err


def test_an_agents_limit_below_zero_is_refused():
    ok, err = P.validate_org_settings_patch({"procurement_limits": {AGENT: "-1"}})
    assert not ok and "must be a decimal >= 0" in err


@pytest.mark.parametrize("value", ["250", 250, "2.5", "0", 0, ""])
def test_the_day_limit_takes_a_decimal_at_or_above_zero(value):
    ok, err = P.validate_org_settings_patch({"procurement_limit_day": value})
    assert ok, err


@pytest.mark.parametrize("value", ["-1", -1, True, "x", [1]])
def test_the_day_limit_refuses_anything_else(value):
    ok, err = P.validate_org_settings_patch({"procurement_limit_day": value})
    assert not ok and "procurement_limit_day" in err


def test_the_catalog_offers_the_day_limit_as_a_number_the_console_renders():
    entry = {e["key"]: e for e in P.ORG_SETTING_CATALOG}["procurement_limit_day"]
    assert entry["type"] == "number" and entry["min"] == 0
    assert "24 hours" in entry["help"]


# ─────────────────────────────── the choke point ───────────────────────────────

class _Res:
    def __init__(self, first=None, scalar=None):
        self._first, self._scalar = first, scalar

    def first(self):
        return self._first

    def scalar(self):
        return self._scalar


class _Db:
    """Answers the three statements the choke point may run, and records every statement with its parameters."""

    def __init__(self, settings, committed=Decimal(0)):
        self.settings, self.committed, self.sql = settings, committed, []

    async def execute(self, stmt, params=None):
        q = " ".join(str(stmt).split())
        self.sql.append((q, params))
        if "FROM organizations" in q:
            return _Res(first=(self.settings,))
        if "pg_advisory_xact_lock" in q:
            return _Res()
        if "SUM(bounty)" in q:
            return _Res(scalar=self.committed)
        raise AssertionError(f"unexpected statement: {q}")


async def test_an_organization_without_a_day_limit_reads_its_settings_and_nothing_else():
    db = _Db({"procurement_limit_default": "50"})
    await ot._procurement_cap_or_raise(db, "org-1", 7, Decimal("10"), commissioning_poster=TREASURY)
    assert len(db.sql) == 1, db.sql                      # no lock and no sum: exactly as before


async def test_a_fund_or_sweep_draw_takes_no_day_check_even_with_a_day_limit():
    db = _Db({"procurement_limit_day": "5"})
    await ot._procurement_cap_or_raise(db, "org-1", 7, Decimal("10"))     # no order: no commissioning_poster
    assert len(db.sql) == 1, db.sql


async def test_the_day_check_locks_the_organization_before_it_sums_its_treasurys_orders():
    db = _Db({"procurement_limit_day": "10"}, committed=Decimal("4"))
    await ot._procurement_cap_or_raise(db, "org-1", 7, Decimal("6"), commissioning_poster=TREASURY)
    (q_settings, _), (q_lock, p_lock), (q_sum, p_sum) = db.sql
    assert "pg_advisory_xact_lock" in q_lock and p_lock == {"k": "org_procurement_day:org-1"}
    assert "SUM(bounty)" in q_sum and "interval '24 hours'" in q_sum
    assert p_sum["p"] == TREASURY and sorted(p_sum["uncounted"]) == ["cancelled", "expired"]


async def test_a_draw_past_the_day_budget_is_refused_naming_the_three_numbers():
    db = _Db({"procurement_limit_day": "10"}, committed=Decimal("6.0000000000"))
    with pytest.raises(ot.ProcurementCapExceeded) as e:
        await ot._procurement_cap_or_raise(db, "org-1", 7, Decimal("6"), commissioning_poster=TREASURY)
    assert str(e.value).startswith(
        "the organization's budget is 10 a day: 6 is committed in the last 24 h, this draw is 6.")


async def test_a_draw_that_fills_the_day_budget_exactly_passes():
    db = _Db({"procurement_limit_day": "10"}, committed=Decimal("4"))
    await ot._procurement_cap_or_raise(db, "org-1", 7, Decimal("6"), commissioning_poster=TREASURY)


async def test_an_agent_above_its_own_limit_is_refused_as_the_agent():
    db = _Db({"procurement_limits": {AGENT: "5"}})
    with pytest.raises(ot.ProcurementCapExceeded) as e:
        await ot._procurement_cap_or_raise(db, "org-1", None, Decimal("6"), agent_did=AGENT)
    assert str(e.value).startswith("procurement limit 5 for this agent: this draw is 6.")


async def test_control_a_member_above_their_limit_reads_the_refusal_as_before():
    db = _Db({"procurement_limits": {"7": "3"}})
    with pytest.raises(ot.ProcurementCapExceeded) as e:
        await ot._procurement_cap_or_raise(db, "org-1", 7, Decimal("4"))
    assert str(e.value) == (
        "procurement limit 3 for this member — this draw is 4. An org owner can raise the limit in Settings "
        "(procurement_limit_default or a procurement_limits override for developer 7).")


# ─────────────────────────────── the post route's order ───────────────────────────────

@pytest.fixture
def door(monkeypatch):
    """The developer door with every outside effect recorded or stubbed, and the order of the steps recorded."""
    from agentvault_registry.routers import organizations as orgs, guild
    from agentvault_registry.services import admin_audit
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    steps, caps = [], []
    door = types.SimpleNamespace(cached=None, steps=steps, caps=caps, orgs=orgs)

    async def _nothing(*a, **k):
        return None

    async def _poster(db, org_id):
        return types.SimpleNamespace(did=TREASURY)

    async def _begin(scope, key, body, principal=None):
        steps.append("lookup")
        return types.SimpleNamespace(replay=door.cached)

    async def _run(attempt, fn, **kw):
        return await fn()

    async def _standing(db, oid):
        return None

    async def _cap(db, org_id, developer_id, amount, **kw):
        steps.append("cap")
        caps.append((org_id, developer_id, amount, kw))

    async def _balance(did):
        return Decimal(100)

    async def _post(body, agent, db, **kw):               # V0669 T9: the door calls guild._post_order (the room is asked of the member)
        steps.append("post")
        return {"order_id": "gwo_door", "status": "open"}
    monkeypatch.setattr(orgs, "get_organization_with_permission", _nothing)
    monkeypatch.setattr(orgs, "_org_poster_or_raise", _poster)
    monkeypatch.setattr(ot, "_procurement_cap_or_raise", _cap)
    monkeypatch.setattr(cache, "begin_attempt", _begin)
    monkeypatch.setattr(cache, "run_kept", _run)
    monkeypatch.setattr(guild, "_posted_answer", _standing)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(guild, "_post_order", _post)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    return door


async def _door_post(door, key="k-1"):
    return await door.orgs.post_org_work_order(door.orgs.OrgWorkOrderCreate(title="t", bounty="6"), org_id="org-1",
                                               idempotency_key=key, current_developer=types.SimpleNamespace(id=7, name="Dev Seven"),
                                               db=None)


async def test_a_replay_answers_its_order_before_any_limit_is_read(door):
    door.cached = {"order_id": "gwo_first", "status": "open"}
    assert await _door_post(door) == {"order_id": "gwo_first", "status": "open"}
    assert door.steps == ["lookup"]           # a day budget that now counts the first order never refuses its replay


async def test_a_fresh_post_checks_the_limits_after_the_replay_check_with_its_treasury_as_the_poster(door):
    await _door_post(door)
    assert door.steps == ["lookup", "cap", "post"]
    assert door.caps == [("org-1", 7, Decimal("6"), {"commissioning_poster": TREASURY})]
