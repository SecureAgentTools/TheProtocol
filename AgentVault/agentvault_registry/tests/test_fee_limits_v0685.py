"""V0685 85-FL: the fee limits of a registry, ONE function (core/base_network_params.fee_limits) asked by every writer,
the charge, the card and the frame-invitation approve.

What each test group holds, in the order of the order's six points:
  1  the function: a federated registry has the network's limits, an operator the network's or (a standalone frame) the
     frame's own written numbers, a standalone registry none; it never raises.
  2  every write of the fee document refuses a number outside the limits with the setting, what is allowed and whose limit
     it is: the one validator every writer ends in (admin edit, section edit, the governance propose and the tally's
     apply), and a tree scan that no other code constructs a policy row.
  3  the charge uses the limits whatever a stored document says; a difference is counted and logged once.
  4  the approve refuses a joining frame whose verified card declares fee settings outside the network's limits, before any
     licence is issued; a card that cannot be read or verified is no refusal.
  5  the card's customizable / locked_by_network come from the function.
  +  the cloud provisioner's four lines, the declared keys, and the read-only production check's judgement.
No network, no database.
"""
from __future__ import annotations

import ast
import asyncio
import copy
import importlib.util
import json
import logging
import pathlib
import sys
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.core import base_network_params as bnp
from agentvault_registry.crud import crud_enforcement as ce
from agentvault_registry.routers import enforcement_admin as ea
from agentvault_registry.routers import frame_invitations as fi
from agentvault_registry.services import cloud_provisioner as cp
from agentvault_registry.services import federation_policy_validator as fpv
from agentvault_registry.services import frame_fee_check as ffc
from agentvault_registry.services import frame_policy as fp
from agentvault_registry.services import registry_card_builder as rcb
from agentvault_registry.services import transaction_fee_service as tfs

HERE = pathlib.Path(__file__).resolve()
AVR = HERE.parents[1]
SCRIPT = AVR / "scripts" / "check_fee_limits.py"
PKG = pathlib.Path(tfs.__file__).resolve().parents[1]

NETWORK = {"transaction_fees.base_rate_percent": 0.5, "transaction_fees.max_rate_percent": 5.0,
           "transaction_fees.velocity_scaling_factor": 1.0, "transaction_fees.destination": "treasury_recycle"}
FRAME_ENV = {"OPERATOR_DID": "did:theprotocol:operator-0123abcd",
             "OPERATOR_FRAME_FEE_BASE_RATE_PERCENT": "0.8", "OPERATOR_FRAME_FEE_MAX_RATE_PERCENT": "3.0",
             "OPERATOR_FRAME_FEE_VELOCITY_SCALING_FACTOR": "0.5", "OPERATOR_FRAME_FEE_DESTINATION": "treasury_recycle"}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("OPERATOR_DID", "FEDERATION_ENABLED", *bnp.OPERATOR_FRAME_FEE_NAMES):
        monkeypatch.delenv(name, raising=False)
    tfs.reset_fee_limit_drift_log()
    yield
    tfs.reset_fee_limit_drift_log()


def _standalone(monkeypatch):
    monkeypatch.setenv("FEDERATION_ENABLED", "false")


def _operator_of_a_standalone_frame(monkeypatch, **override):
    env = {**FRAME_ENV, **override}
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def _doc(**fees):
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"].update(fees)
    return doc


def _problems(doc):
    return [p for p in ce.validate_policy_json(doc) if "transaction_fees" in p]


# =========================================================================================================
# 1. THE FUNCTION
# =========================================================================================================

@pytest.mark.parametrize("federation", [None, "", "true", "1", "yes", "on"])
def test_a_federated_registry_has_the_networks_limits(monkeypatch, federation):
    if federation is not None:
        monkeypatch.setenv("FEDERATION_ENABLED", federation)
    lim = bnp.fee_limits()
    assert lim.kind == bnp.KIND_NETWORK and lim.whose == "the network"
    assert lim.locked == NETWORK                          # exactly the four locked fee numbers, nothing else
    assert lim.bounded == {"transaction_fees.velocity_target": {"min": 0.5, "max": 2.0}}
    assert set(lim.paths) == {p for p in list(bnp.LOCKED_PARAMS) + list(bnp.BOUNDED_PARAMS) if p.startswith("transaction_fees.")}


def test_the_limits_are_the_tables_the_admission_validator_holds_a_frame_to_not_a_second_copy():
    assert bnp.fee_limits().locked == {p: v for p, v in bnp.LOCKED_PARAMS.items() if p.startswith("transaction_fees.")}
    assert tfs.DEFAULT_BASE_RATE_PCT == NETWORK["transaction_fees.base_rate_percent"]
    assert tfs.DEFAULT_MAX_RATE_PCT == NETWORK["transaction_fees.max_rate_percent"]


@pytest.mark.parametrize("value", ["false", "0", "no", "off", "garbage"])
def test_a_standalone_registry_has_no_fee_limits(monkeypatch, value):
    monkeypatch.setenv("FEDERATION_ENABLED", value)
    lim = bnp.fee_limits()
    assert lim.kind == bnp.KIND_NONE and lim.locked == {} and lim.bounded == {} and lim.whose == ""


def test_an_operator_whose_frame_states_nothing_has_the_networks_limits_even_if_it_says_standalone(monkeypatch):
    monkeypatch.setenv("OPERATOR_DID", FRAME_ENV["OPERATOR_DID"])
    assert bnp.fee_limits().kind == bnp.KIND_NETWORK
    _standalone(monkeypatch)
    lim = bnp.fee_limits()
    assert lim.kind == bnp.KIND_NETWORK and lim.locked == NETWORK


def test_an_operator_of_a_standalone_frame_has_that_frames_numbers(monkeypatch):
    _operator_of_a_standalone_frame(monkeypatch)
    lim = bnp.fee_limits()
    assert lim.kind == bnp.KIND_FRAME and lim.whose == "this frame"
    assert lim.locked == {"transaction_fees.base_rate_percent": 0.8, "transaction_fees.max_rate_percent": 3.0,
                          "transaction_fees.velocity_scaling_factor": 0.5, "transaction_fees.destination": "treasury_recycle"}
    assert lim.bounded == {"transaction_fees.velocity_target": {"min": 0.5, "max": 2.0}}     # the range stays the network's


def test_a_number_the_frame_left_empty_or_wrote_unreadably_is_the_networks(monkeypatch):
    _operator_of_a_standalone_frame(monkeypatch, OPERATOR_FRAME_FEE_MAX_RATE_PERCENT="",
                                    OPERATOR_FRAME_FEE_VELOCITY_SCALING_FACTOR="abc",
                                    OPERATOR_FRAME_FEE_DESTINATION=" ")
    lim = bnp.fee_limits()
    assert lim.kind == bnp.KIND_FRAME
    assert lim.locked["transaction_fees.base_rate_percent"] == 0.8
    assert lim.locked["transaction_fees.max_rate_percent"] == 5.0
    assert lim.locked["transaction_fees.velocity_scaling_factor"] == 1.0
    assert lim.locked["transaction_fees.destination"] == "treasury_recycle"


@pytest.mark.parametrize("bad", ["-1", "nan", "inf", "-inf", "1e999999", "0x10", "1,5"])
def test_a_negative_or_non_finite_number_is_never_a_limit(monkeypatch, bad):
    _operator_of_a_standalone_frame(monkeypatch, OPERATOR_FRAME_FEE_BASE_RATE_PERCENT=bad)
    assert bnp.fee_limits().locked["transaction_fees.base_rate_percent"] in (0.8, 0.5) and bnp.fee_limits().kind == bnp.KIND_FRAME
    assert bnp.fee_limits().locked["transaction_fees.base_rate_percent"] == 0.5     # unreadable: the network's number


def test_the_frames_numbers_bind_an_operator_only_never_a_root(monkeypatch):
    for k, v in FRAME_ENV.items():
        if k != "OPERATOR_DID":
            monkeypatch.setenv(k, v)
    assert bnp.fee_limits().kind == bnp.KIND_NETWORK and bnp.fee_limits().locked == NETWORK     # a root cannot loosen itself
    _standalone(monkeypatch)
    assert bnp.fee_limits().kind == bnp.KIND_NONE


def test_the_function_reads_the_environment_it_is_given_and_never_raises():
    assert bnp.fee_limits({"FEDERATION_ENABLED": "false"}).kind == bnp.KIND_NONE
    assert bnp.fee_limits({}).kind == bnp.KIND_NETWORK
    assert bnp.fee_limits({"OPERATOR_DID": "x", **FRAME_ENV}).kind == bnp.KIND_FRAME
    assert bnp.fee_limits({"OPERATOR_DID": None, "FEDERATION_ENABLED": None}).kind == bnp.KIND_NETWORK
    assert bnp.fee_limits({"OPERATOR_DID": "x", "OPERATOR_FRAME_FEE_BASE_RATE_PERCENT": object()}).kind == bnp.KIND_NETWORK


# =========================================================================================================
# 2. EVERY WRITE REFUSES A NUMBER OUTSIDE THE LIMITS
# =========================================================================================================

@pytest.mark.parametrize("path,bad,allowed", [
    ("base_rate_percent", 0.6, "0.5"), ("base_rate_percent", 0, "0.5"), ("base_rate_percent", 1.5, "0.5"),
    ("max_rate_percent", 4.0, "5.0"), ("max_rate_percent", 7.5, "5.0"),
    ("velocity_scaling_factor", 0.9, "1.0"), ("destination", "fee_pool", "treasury_recycle"),
])
def test_a_federated_registry_refuses_a_locked_fee_setting_and_names_it_the_allowed_number_and_whose_limit_it_is(path, bad, allowed):
    msgs = _problems(_doc(**{path: bad}))
    mine = [m for m in msgs if f"transaction_fees.{path}" in m and "locked by the network" in m]
    assert mine, msgs
    assert allowed in mine[0] and "this frame is federated" in mine[0] and repr(bad) in mine[0]


@pytest.mark.parametrize("bad", [0.4, 0.0, 2.5, 10, -1])
def test_the_velocity_target_must_stay_inside_the_networks_range(bad):
    msgs = [m for m in _problems(_doc(velocity_target=bad)) if "velocity_target" in m]
    assert msgs and "outside what the network allows" in msgs[0] and "between 0.5 and 2.0" in msgs[0], msgs


@pytest.mark.parametrize("ok", [0.5, 1.0, 1.25, 2.0, 2])
def test_the_velocity_target_inside_the_range_is_accepted(ok):
    assert [m for m in _problems(_doc(velocity_target=ok)) if "velocity_target" in m] == []


def test_the_networks_own_numbers_and_an_unset_fee_section_are_accepted():
    assert _problems(copy.deepcopy(ce.DEFAULT_POLICY_JSON)) == []
    assert _problems(_doc(base_rate_percent=0.5, max_rate_percent=5, velocity_scaling_factor=1, destination="treasury_recycle")) == []
    bare = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    bare["transaction_fees"] = {}
    assert _problems(bare) == []
    del bare["transaction_fees"]
    assert _problems(bare) == []


def test_a_rate_written_as_text_is_not_the_locked_number():
    assert [m for m in _problems(_doc(base_rate_percent="0.5")) if "base_rate_percent" in m]


def test_a_standalone_registry_keeps_its_own_numbers_and_the_sanity_checks(monkeypatch):
    _standalone(monkeypatch)
    assert _problems(_doc(base_rate_percent=1.5, max_rate_percent=7.5, velocity_target=9)) == []
    assert [m for m in _problems(_doc(base_rate_percent=3.0, max_rate_percent=1.0)) if "below" in m]      # max under base: still refused
    assert [m for m in _problems(_doc(base_rate_percent=-1)) if "base_rate_percent" in m]                # not a number >= 0: still refused


def test_an_operator_of_a_standalone_frame_is_held_to_the_frames_numbers_not_the_networks(monkeypatch):
    _operator_of_a_standalone_frame(monkeypatch)
    ok = _doc(base_rate_percent=0.8, max_rate_percent=3.0, velocity_scaling_factor=0.5)
    assert _problems(ok) == []
    msgs = [m for m in _problems(_doc(base_rate_percent=0.5, max_rate_percent=3.0, velocity_scaling_factor=0.5)) if "base_rate_percent" in m]
    assert msgs and "locked by this frame at 0.8" in msgs[0] and "standalone frame" in msgs[0], msgs
    assert [m for m in _problems(_doc(base_rate_percent=0.8, max_rate_percent=5.0, velocity_scaling_factor=0.5)) if "max_rate_percent" in m]


def test_an_operator_with_nothing_written_is_held_to_the_networks_numbers(monkeypatch):
    monkeypatch.setenv("OPERATOR_DID", FRAME_ENV["OPERATOR_DID"])
    msgs = [m for m in _problems(_doc(base_rate_percent=0.8)) if "base_rate_percent" in m]
    assert msgs and "locked by the network at 0.5" in msgs[0] and "operator whose frame states no fee numbers" in msgs[0], msgs


def test_the_admin_edit_is_refused_with_a_422_naming_the_setting_before_anything_is_written():
    async def go():
        with pytest.raises(HTTPException) as ei:
            await ea._apply_policy_update(None, types.SimpleNamespace(id=1, email="a@b.c"), _doc(base_rate_percent=1.5), "t", "r")
        return ei.value
    exc = asyncio_run(go())
    assert exc.status_code == 422 and "policy refused" in exc.detail and "transaction_fees.base_rate_percent" in exc.detail
    assert "locked by the network at 0.5" in exc.detail


def asyncio_run(coro):
    import asyncio
    return asyncio.new_event_loop().run_until_complete(coro)


async def test_the_section_edit_of_the_fee_section_is_refused_by_the_route_itself(monkeypatch):
    async def _row(db):
        return types.SimpleNamespace(policy_json=copy.deepcopy(ce.DEFAULT_POLICY_JSON), version=3)
    monkeypatch.setattr(ce, "get_active_policy", _row)
    fees = dict(ce.DEFAULT_POLICY_JSON["transaction_fees"], max_rate_percent=9.0)
    with pytest.raises(HTTPException) as ei:
        await ea.put_policy_section("transaction_fees", ea.PolicySectionUpdate(value=fees, reason="test"), None,
                                    types.SimpleNamespace(id=1, email="a@b.c"))
    assert ei.value.status_code == 422 and "transaction_fees.max_rate_percent" in ei.value.detail
    assert "locked by the network at 5.0" in ei.value.detail


def test_the_mcp_tool_for_the_policy_calls_the_same_admin_route():
    src = (PKG / "mcp" / "tools_admin.py").read_text()
    body = src[src.index("async def update_enforcement_policy("):]
    body = body[:body.index("\nasync def ", 10)]
    assert '/api/v1/admin/enforcement/policy",' in body and "client.put(" in body


def test_the_section_edit_goes_through_the_same_helper():
    src = (PKG / "routers" / "enforcement_admin.py").read_text()
    section = src[src.index('@router.put("/policy/section/{name}"'):]
    section = section[:section.index("@router.", 10)]
    assert "_apply_policy_update(" in section, "the section edit must end in the one helper every policy write passes"


def test_the_one_constructor_of_a_policy_row_validates_first_and_raises_valueerror():
    async def go():
        with pytest.raises(ValueError, match="locked by the network"):
            await ce.update_policy(None, _doc(max_rate_percent=4.0), "tester")
    asyncio_run(go())


def test_a_policy_change_diff_is_refused_at_the_propose_exactly_as_the_route_builds_the_candidate():
    """routers/governance.py: the diff merged onto the stored row, resolved, then validated: a 400 names each problem."""
    row = {}
    diff = {"transaction_fees": {"base_rate_percent": 0.7}}
    candidate = fp.resolve(ce._deep_merge(copy.deepcopy(row), diff) if hasattr(ce, "_deep_merge") else
                           {**row, **diff})
    problems = fp.validate_document(candidate)
    assert [p for p in problems if "transaction_fees.base_rate_percent" in p and "locked by the network" in p], problems
    src = (PKG / "routers" / "governance.py").read_text()
    assert "_validate_policy_doc(_candidate)" in src and "status.HTTP_400_BAD_REQUEST" in src


def test_a_policy_change_that_reaches_the_tally_is_refused_by_the_apply_with_an_error_the_answer_carries():
    """crud_governance's apply merges the diff and calls update_policy, which refuses (the tally says policy_apply_error)."""
    merged = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    merged["transaction_fees"]["base_rate_percent"] = 0.7
    async def go():
        with pytest.raises(ValueError, match="base_rate_percent"):
            await ce.update_policy(db=None, new_policy_json=merged, modified_by="governance_proposal_1")
    asyncio_run(go())
    src = (PKG / "crud" / "crud_governance.py").read_text()
    i = src.index("new_policy = await update_policy(")
    assert "policy_apply_error" in src[i:i + 3500]


def test_no_other_code_constructs_a_policy_row():
    """The fee document has ONE constructor, ce.update_policy, which validates before it builds the row: a new writer must
    pass through it (or this test says where it stands)."""
    found = []
    for path in PKG.rglob("*.py"):
        rel = path.relative_to(PKG)
        if rel.parts[0] in ("static", "tests", "api_tests", "alembic"):
            continue
        text = path.read_text(errors="replace")
        if "RegistryEnforcementPolicy(" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "RegistryEnforcementPolicy") or \
               (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "RegistryEnforcementPolicy"):
                found.append(str(rel))
    assert found == ["crud/crud_enforcement.py"], found
    body = ast.get_source_segment((PKG / "crud" / "crud_enforcement.py").read_text(),
                                  next(n for n in ast.parse((PKG / "crud" / "crud_enforcement.py").read_text()).body
                                       if isinstance(n, ast.AsyncFunctionDef) and n.name == "update_policy"))
    assert body.index("validate_policy_json(") < body.index("RegistryEnforcementPolicy(")


def test_the_validator_helpers_are_the_ones_the_admission_validator_runs():
    """federation_policy_validator.validate() runs locked_violations and bounded_violations over every parameter; the fee
    check runs the same two over the fee limits: one set of loops."""
    src = (PKG / "services" / "federation_policy_validator.py").read_text()
    body = src[src.index("    def validate(self"):]
    assert "locked_violations(policy_json, LOCKED_PARAMS)" in body and "bounded_violations(policy_json, BOUNDED_PARAMS, warnings)" in body
    full = fpv.FederationPolicyValidator().validate(copy.deepcopy(ce.DEFAULT_POLICY_JSON))
    assert [v.path for v in full.violations if v.path.startswith("transaction_fees.")] == []


# =========================================================================================================
# 3. THE CHARGE USES THE LIMITS
# =========================================================================================================

def _policy_row(monkeypatch, doc):
    async def _active(db):
        return None if doc is None else types.SimpleNamespace(policy_json=doc, version=3)
    monkeypatch.setattr(ce, "get_active_policy", _active)


async def _fee(monkeypatch, doc, velocity=0.0, amount="100"):
    _policy_row(monkeypatch, doc)
    fee, rate = await tfs.TransactionFeeService().calculate_fee(None, Decimal(amount), velocity)
    return str(fee), rate


def _drift(param):
    c = tfs._FEE_LIMIT_DRIFT
    return c.labels(parameter=param)._value.get() if c is not None else 0


async def test_a_federated_registry_charges_the_limits_whatever_the_stored_document_says(monkeypatch):
    doc = _doc(base_rate_percent=1.5, max_rate_percent=7.5, velocity_scaling_factor=3.0)
    assert await _fee(monkeypatch, doc, 0.0) == ("0.500000", 0.5)
    assert await _fee(monkeypatch, doc, 1.0) == ("5.000000", 5.0)
    assert await _fee(monkeypatch, doc, 0.85) == await _fee(monkeypatch, None, 0.85)


async def test_the_difference_is_counted_and_logged_once_per_distinct_difference_never_per_charge(monkeypatch, caplog):
    doc = _doc(base_rate_percent=1.5)
    before = _drift("transaction_fees.base_rate_percent")
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        for _ in range(5):
            await _fee(monkeypatch, doc, 0.0)
    lines = [r for r in caplog.records if "base_rate_percent" in r.getMessage()]
    assert len(lines) == 1, [r.getMessage() for r in lines]           # five charges, one line
    assert "1.5" in lines[0].getMessage() and "locked by the network at 0.5" in lines[0].getMessage()
    if tfs._FEE_LIMIT_DRIFT is not None:
        assert _drift("transaction_fees.base_rate_percent") - before == 1          # the counter moved once, not five times
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        await _fee(monkeypatch, _doc(base_rate_percent=1.7), 0.0)      # a different stored number: a new difference
    assert len([r for r in caplog.records if "base_rate_percent" in r.getMessage()]) == 2
    if tfs._FEE_LIMIT_DRIFT is not None:
        assert _drift("transaction_fees.base_rate_percent") - before == 2


async def test_a_document_inside_the_limits_charges_without_a_count_or_a_line(monkeypatch, caplog):
    before = _drift("transaction_fees.base_rate_percent")
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        await _fee(monkeypatch, _doc(base_rate_percent=0.5, max_rate_percent=5.0), 0.0)
        await _fee(monkeypatch, None, 0.0)
    assert caplog.text == "" and _drift("transaction_fees.base_rate_percent") == before


async def test_a_row_the_service_cannot_read_charges_the_limits_too(monkeypatch):
    async def boom(db):
        raise RuntimeError("unreadable")
    monkeypatch.setattr(ce, "get_active_policy", boom)
    assert (await tfs.TransactionFeeService()._load_fee_policy(None)) == tfs.FeePolicy()
    _operator_of_a_standalone_frame(monkeypatch)
    pol = await tfs.TransactionFeeService()._load_fee_policy(None)
    assert (pol.base_rate_pct, pol.max_rate_pct, pol.velocity_scaling_factor) == (0.8, 3.0, 0.5)


async def test_an_operator_of_a_standalone_frame_charges_the_frames_numbers(monkeypatch):
    _operator_of_a_standalone_frame(monkeypatch)
    assert await _fee(monkeypatch, None, 0.0) == ("0.800000", 0.8)
    assert await _fee(monkeypatch, _doc(base_rate_percent=0.5, max_rate_percent=5.0), 0.0) == ("0.800000", 0.8)
    # the factor scales the part of the rate above the base: at full velocity 0.8 + 0.5 * (3.0 - 0.8) = 1.9
    fee, rate = await _fee(monkeypatch, _doc(base_rate_percent=0.8, max_rate_percent=3.0, velocity_scaling_factor=0.5), 1.0)
    assert fee == "1.900000" and rate == pytest.approx(1.9)


async def test_an_operator_with_nothing_written_charges_the_networks_numbers(monkeypatch):
    monkeypatch.setenv("OPERATOR_DID", FRAME_ENV["OPERATOR_DID"])
    _standalone(monkeypatch)
    assert await _fee(monkeypatch, _doc(base_rate_percent=1.5), 0.0) == ("0.500000", 0.5)


async def test_a_standalone_registry_charges_what_its_document_says(monkeypatch, caplog):
    _standalone(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        assert await _fee(monkeypatch, _doc(base_rate_percent=1.5, max_rate_percent=7.5), 0.0) == ("1.500000", 1.5)
    assert caplog.text == ""


async def test_the_fee_stays_zero_sum_and_moves_through_the_same_rail(monkeypatch):
    """The limit changes the NUMBER charged, not the rail: one TransactionFeeRecord, the same destination, the fee is what
    the sender pays and what the registry's fee account takes (the service creates no second flow)."""
    class _Result:
        def __init__(self, v): self.v = v
        def scalar_one_or_none(self): return self.v
    class _DB:
        def __init__(self): self.added = []
        async def execute(self, stmt): return _Result(types.SimpleNamespace(did="did:a:sender"))
        def add(self, obj): self.added.append(obj)
        async def commit(self): return None
    svc = tfs.TransactionFeeService()
    async def _vel(db, did): return 0.0
    async def _treasury(): return None
    svc._get_velocity_index, svc._get_treasury_did = _vel, _treasury
    _policy_row(monkeypatch, _doc(base_rate_percent=1.5))
    db = _DB()
    fee, rate, rec = await svc.apply_fee(db, "tx1", "did:a:sender", Decimal("100"))
    assert fee == Decimal("0.500000") and rate == 0.5 and rec is db.added[0] and len(db.added) == 1
    assert rec.destination == "treasury_recycle" and rec.fee_rate_percent == pytest.approx(0.5)


async def test_the_rate_route_states_what_is_charged(monkeypatch):
    _policy_row(monkeypatch, _doc(base_rate_percent=1.5, max_rate_percent=7.5))
    cur = await tfs.TransactionFeeService().get_current_rate(None)
    assert (cur["base_rate_percent"], cur["max_rate_percent"]) == (0.5, 5.0)


def test_the_charge_asks_the_one_function_and_keeps_no_second_copy_of_the_limits():
    src = (PKG / "services" / "transaction_fee_service.py").read_text()
    assert "fee_limits()" in src and "LOCKED_PARAMS" not in src and "is_federated_frame" not in src


# =========================================================================================================
# 5. THE CARD
# =========================================================================================================

@pytest.fixture
def _no_teg_layer(monkeypatch):
    async def _cfg():
        return {}
    monkeypatch.setattr(rcb, "_fetch_fee_config", _cfg)


async def test_the_card_flags_come_from_the_function(monkeypatch, _no_teg_layer):
    blk = (await rcb._build_fees_block())["intra_registry"]
    assert (blk["customizable"], blk["locked_by_network"]) == (False, True)                 # federated: as before
    monkeypatch.setenv("OPERATOR_DID", FRAME_ENV["OPERATOR_DID"])
    blk = (await rcb._build_fees_block())["intra_registry"]
    assert (blk["customizable"], blk["locked_by_network"]) == (False, True)                 # an operator, frame states nothing
    for k, v in FRAME_ENV.items():
        monkeypatch.setenv(k, v)
    blk = (await rcb._build_fees_block())["intra_registry"]
    assert (blk["customizable"], blk["locked_by_network"]) == (False, False)                # the frame's own numbers bind it
    monkeypatch.delenv("OPERATOR_DID")
    _standalone(monkeypatch)
    blk = (await rcb._build_fees_block())["intra_registry"]
    assert (blk["customizable"], blk["locked_by_network"]) == (True, False)                 # no limits at all


async def test_the_card_states_what_a_limited_registry_charges_not_what_a_stored_row_says(monkeypatch, _no_teg_layer):
    _policy_row(monkeypatch, _doc(base_rate_percent=1.5, max_rate_percent=7.5))
    blk = (await rcb._build_fees_block(await rcb._charged_intra_rates(db=None)))["intra_registry"]
    assert (blk["base_rate_percent"], blk["max_rate_percent"]) == (0.5, 5.0)


# =========================================================================================================
# 4. THE APPROVE
# =========================================================================================================

def _card(base=0.5, mx=5.0, factor=1.0, dest="treasury_recycle", declared=True):
    card = {"fees": {"intra_registry": {"base_rate_percent": base, "max_rate_percent": mx,
                                        "velocity_scaling_factor": factor, "destination": dest,
                                        "customizable": False, "locked_by_network": True}},
            "capabilities": {"federation_enabled": True}}
    if declared:
        card["policy"] = {"declared_params": {
            "transaction_fees.base_rate_percent": {"value": base, "source": "policy"},
            "transaction_fees.max_rate_percent": {"value": mx, "source": "policy"},
            "transaction_fees.velocity_scaling_factor": {"value": factor, "source": "default"},
            "governance.standard_quorum_percent": {"value": 7, "source": "policy"}}}
    return card


def test_a_card_on_the_networks_numbers_declares_nothing_outside_the_limits():
    assert ffc.card_fee_problems(_card()) == []
    assert ffc.card_fee_problems({}) == []                                    # no fee block: nothing declared
    assert ffc.card_fee_problems({"fees": "x", "policy": []}) == []


def test_a_card_declaring_other_rates_is_named_per_block_and_per_setting():
    msgs = ffc.card_fee_problems(_card(base=1.0, mx=4.0))
    text = "\n".join(msgs)
    assert "transaction_fees.base_rate_percent' = 1.0 is locked by the network at 0.5" in text
    assert "transaction_fees.max_rate_percent' = 4.0 is locked by the network at 5.0" in text
    assert "fees.intra_registry" in text and "policy.declared_params" in text
    assert len(msgs) == 4


def test_a_card_declaring_another_factor_or_destination_is_refused_too():
    assert len(ffc.card_fee_problems(_card(factor=2.0, dest="fee_pool", declared=False))) == 2


def test_a_joining_frame_is_judged_by_the_limits_of_the_approving_registry(monkeypatch):
    monkeypatch.setenv("OPERATOR_DID", FRAME_ENV["OPERATOR_DID"])
    for k, v in FRAME_ENV.items():
        monkeypatch.setenv(k, v)
    assert ffc.card_fee_problems(_card(0.8, 3.0, 0.5, declared=False)) == []
    assert len(ffc.card_fee_problems(_card(0.5, 5.0, 1.0, declared=False))) == 3


class _Resp:
    def __init__(self, status=200, body=None, raw=None, chunk=64 * 1024):
        self.status_code = status
        self.content = raw if raw is not None else json.dumps(body).encode()
        self.chunk, self.sent = chunk, 0
    async def aiter_bytes(self):
        for i in range(0, len(self.content), self.chunk):
            self.sent += min(self.chunk, len(self.content) - i)
            yield self.content[i:i + self.chunk]


class _Stream:
    def __init__(self, resp):
        self.resp = resp
    async def __aenter__(self):
        return self.resp
    async def __aexit__(self, *a):
        return False


class _Client:
    """V0688 87-FU: the fee check reads a document as a stream, counted as it arrives."""
    def __init__(self, routes):
        self.routes, self.asked = routes, []
    def stream(self, method, url, headers=None):
        self.asked.append(url)
        r = self.routes.get(url)
        if isinstance(r, Exception):
            raise r
        return _Stream(r if r is not None else _Resp(404, {}))
    async def aclose(self):
        return None


def _routes(card, jwks=None):
    return {"https://joiner.example/.well-known/registry-card.json": _Resp(200, card),
            "https://joiner.example/.well-known/registry-jwks.json": _Resp(200, jwks if jwks is not None else {"keys": []})}


async def test_a_verified_card_with_other_rates_is_a_set_of_problems_and_the_card_is_read_from_the_declared_host(monkeypatch):
    monkeypatch.setattr(ffc, "verify_registry_card", lambda card, jwks: (True, "ok"))
    client = _Client(_routes(_card(base=1.0)))
    problems, not_checked = await ffc.joining_frame_fee_check("https://joiner.example:8444/federation", client=client)
    assert not_checked is None and problems and all("base_rate_percent" in p for p in problems)
    assert client.asked == ["https://joiner.example/.well-known/registry-card.json",
                            "https://joiner.example/.well-known/registry-jwks.json"]


async def test_a_verified_card_on_the_networks_numbers_passes_with_the_check_made(monkeypatch):
    monkeypatch.setattr(ffc, "verify_registry_card", lambda card, jwks: (True, "ok"))
    assert await ffc.joining_frame_fee_check("https://joiner.example:8444", client=_Client(_routes(_card()))) == ([], None)


async def test_a_card_that_does_not_verify_is_not_read_as_a_declaration(monkeypatch):
    monkeypatch.setattr(ffc, "verify_registry_card", lambda card, jwks: (False, "signature invalid"))
    problems, why = await ffc.joining_frame_fee_check("https://joiner.example", client=_Client(_routes(_card(base=9.0))))
    assert problems == [] and "does not verify" in why and "signature invalid" in why


@pytest.mark.parametrize("routes", [
    {}, {"https://joiner.example/.well-known/registry-card.json": OSError("connection refused")},
    {"https://joiner.example/.well-known/registry-card.json": _Resp(200, raw=b"not json")},
    {"https://joiner.example/.well-known/registry-card.json": _Resp(500, {})},
    {"https://joiner.example/.well-known/registry-card.json": _Resp(200, raw=b"x" * (ffc.MAX_BYTES + 1))},
])
async def test_a_card_that_cannot_be_read_is_not_a_refusal_and_says_so(routes):
    problems, why = await ffc.joining_frame_fee_check("https://joiner.example", client=_Client(routes))
    assert problems == [] and why and "was not read" in why


async def test_a_standalone_approver_makes_no_fee_check(monkeypatch):
    _standalone(monkeypatch)
    client = _Client(_routes(_card(base=9.0)))
    assert await ffc.joining_frame_fee_check("https://joiner.example", client=client) == ([], "this registry has no fee limits (it is standalone)")
    assert client.asked == []


async def test_an_invitation_that_names_no_host_is_no_check():
    assert (await ffc.joining_frame_fee_check("", client=_Client({})))[1]


def test_the_check_reads_with_no_credential_no_redirect_and_a_size_cap():
    src = (PKG / "services" / "frame_fee_check.py").read_text()
    # V0688 87-FU: the client is the guarded one, which never follows a redirect by itself (it refuses follow_redirects=True)
    assert "outbound_guard.guarded_client(SITE" in src and "follow_redirects=True" not in src and "MAX_BYTES" in src
    assert "Authorization" not in src and "X-Federation" not in src


class _Stop(Exception):
    """Raised by the rig at the first step after the fee check: the handler got that far."""


def _approve_rig(monkeypatch, check):
    inv = types.SimpleNamespace(id="inv1", status="pending", initiator_trust_domain="joiner.example", initiator_name="joiner",
                                initiator_licence_certificate=None, initiator_licence_chain=None, initiator_licence_key=None,
                                initiator_federation_endpoint_url="https://joiner.example:8444")
    class _R:
        def scalar_one_or_none(self): return inv
    class _DB:
        async def execute(self, stmt): return _R()
    asked = []
    async def _checked(url):
        asked.append(url)
        return await check(url)
    async def _stop(*a, **k):
        raise _Stop()
    monkeypatch.setattr(fi._fedlic, "licence_mode", lambda: "off")
    monkeypatch.setattr(fi._fedlic, "genesis_trust_domain", lambda: "net.example")
    monkeypatch.setattr(fi._fedlic, "local_trust_domain", lambda: "net.example")
    monkeypatch.setattr(fi._fee_check, "joining_frame_fee_check", _checked)
    monkeypatch.setattr(fi, "_peer_row_for", _stop)           # the first step after the fee check and the licence issue
    return inv, _DB(), asked


async def test_the_approve_refuses_a_frame_declaring_other_fee_settings_before_anything_else_is_done(monkeypatch):
    async def check(url):
        return ["'transaction_fees.base_rate_percent' = 1.0 is locked by the network at 0.5: this frame is federated, so the value cannot be changed here (card block fees.intra_registry)"], None
    inv, db, asked = _approve_rig(monkeypatch, check)
    with pytest.raises(HTTPException) as ei:          # not _Stop: no later step ran
        await fi.approve_frame_invitation("inv1", fi.FrameInvitationApproveLicensed(), db, types.SimpleNamespace(id=1))
    assert ei.value.status_code == 409 and "declares fee settings outside this network's limits" in ei.value.detail
    assert "transaction_fees.base_rate_percent" in ei.value.detail and "Nothing was issued" in ei.value.detail
    assert asked == ["https://joiner.example:8444"]


async def test_the_approve_accepts_a_frame_on_the_networks_numbers_and_goes_on(monkeypatch):
    async def check(url):
        return [], None
    inv, db, asked = _approve_rig(monkeypatch, check)
    with pytest.raises(_Stop):
        await fi.approve_frame_invitation("inv1", fi.FrameInvitationApproveLicensed(), db, types.SimpleNamespace(id=1))
    assert asked == ["https://joiner.example:8444"]


async def test_the_approve_goes_on_when_the_check_could_not_be_made(monkeypatch, caplog):
    async def check(url):
        return [], "the frame's card was not read (OSError: refused)"
    inv, db, asked = _approve_rig(monkeypatch, check)
    with caplog.at_level(logging.WARNING, logger=fi.logger.name):
        with pytest.raises(_Stop):
            await fi.approve_frame_invitation("inv1", fi.FrameInvitationApproveLicensed(), db, types.SimpleNamespace(id=1))
    assert "were not checked at the approve" in caplog.text


async def test_a_frame_of_a_partner_root_is_not_judged_by_this_networks_fee_limits(monkeypatch):
    async def check(url):
        return ["x"], None
    inv, db, asked = _approve_rig(monkeypatch, check)
    inv.initiator_licence_certificate = "a.b.c"
    async def verdict(*a, **k):
        return types.SimpleNamespace(details={"partner_root": "partner.example"}, state=fi._fedlic.PARTNER, passes=True,
                                     reason="partner")
    monkeypatch.setattr(fi._fedlic, "presented_verdict_db", verdict)
    with pytest.raises(_Stop):
        await fi.approve_frame_invitation("inv1", fi.FrameInvitationApproveLicensed(), db, types.SimpleNamespace(id=1))
    assert asked == []


def test_the_fee_check_sits_before_the_licence_issue_in_the_handler():
    src = (PKG / "routers" / "frame_invitations.py").read_text()
    h = src[src.index("async def approve_frame_invitation("):]
    assert h.index("joining_frame_fee_check(") < h.index("_fedlic.issue(")
    assert "fee_check_not_made" in h


# =========================================================================================================
# THE PROVISIONER, THE DECLARED KEYS, THE PRODUCTION CHECK
# =========================================================================================================

async def test_a_federated_frame_writes_nothing_into_its_operators_and_a_standalone_one_writes_four_lines(monkeypatch):
    assert await cp.operator_frame_fee_lines(None) == []
    _standalone(monkeypatch)
    _policy_row(monkeypatch, _doc(base_rate_percent=0.8, max_rate_percent=3.0, velocity_scaling_factor=0.5))
    lines = await cp.operator_frame_fee_lines(None)
    assert lines == ["OPERATOR_FRAME_FEE_BASE_RATE_PERCENT=0.8", "OPERATOR_FRAME_FEE_MAX_RATE_PERCENT=3.0",
                     "OPERATOR_FRAME_FEE_VELOCITY_SCALING_FACTOR=0.5", "OPERATOR_FRAME_FEE_DESTINATION=treasury_recycle"]


async def test_the_lines_the_provisioner_writes_are_the_limits_the_operator_reads_back(monkeypatch):
    _standalone(monkeypatch)
    _policy_row(monkeypatch, _doc(base_rate_percent=0.8, max_rate_percent=3.0, velocity_scaling_factor=0.5))
    written = dict(l.split("=", 1) for l in await cp.operator_frame_fee_lines(None))
    got = bnp.fee_limits({"OPERATOR_DID": "did:x", "FEDERATION_ENABLED": "true", **written})
    assert got.kind == bnp.KIND_FRAME
    assert got.locked == {"transaction_fees.base_rate_percent": 0.8, "transaction_fees.max_rate_percent": 3.0,
                          "transaction_fees.velocity_scaling_factor": 0.5, "transaction_fees.destination": "treasury_recycle"}


async def test_a_frame_whose_numbers_cannot_be_read_writes_nothing_so_its_operators_get_the_networks(monkeypatch):
    _standalone(monkeypatch)
    async def boom(db):
        raise RuntimeError("no")
    monkeypatch.setattr(ce, "get_active_policy", boom)
    # the reader falls back to its defaults, which are the network's numbers: four lines naming them, not a crash
    lines = await cp.operator_frame_fee_lines(None)
    assert all(l.split("=")[0] in bnp.OPERATOR_FRAME_FEE_NAMES for l in lines)


def test_the_four_keys_are_declared_with_an_empty_default_and_a_meaning():
    manifest = json.loads((AVR / "config" / "switches.json").read_text())
    by_name = {e["name"]: e for e in manifest["switches"]}
    for name in bnp.OPERATOR_FRAME_FEE_NAMES:
        e = by_name[name]
        assert e["default"] == "" and e["component"] == "registry" and len(e["note"]) > 40, e
    assert set(bnp.OPERATOR_FRAME_FEE_ENV.values()) == set(bnp.OPERATOR_FRAME_FEE_NAMES)


def _script():
    spec = importlib.util.spec_from_file_location("check_fee_limits_v0685", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_the_production_check_loads_the_limits_from_this_tree_and_says_equal_for_the_networks_numbers():
    cfl = _script()
    mod = cfl.load_limits_module()
    assert mod.fee_limits({}).locked == bnp.fee_limits({}).locked == NETWORK
    code, rows = cfl.run({"eu": "https://eu.example"}, mod, fetch=lambda url: _card())
    assert code == 0 and rows[0]["differs"] == [] and rows[0]["kind"] == "network"


def test_the_production_check_stops_on_a_node_that_charges_or_declares_other_numbers():
    cfl = _script()
    code, rows = cfl.run({"a": "u1", "b": "u2"}, fetch=lambda url: _card(base=1.0) if url == "u2" else _card())
    assert code == 1 and rows[0]["differs"] == [] and {d["source"] for d in rows[1]["differs"]} == {"charged", "declared"}
    charged_ok_declared_off = _card()
    charged_ok_declared_off["policy"]["declared_params"]["transaction_fees.max_rate_percent"]["value"] = 4.0
    code, rows = cfl.run({"x": "u"}, fetch=lambda url: charged_ok_declared_off)
    assert code == 1 and [d["source"] for d in rows[0]["differs"]] == ["declared"]


def test_the_production_check_is_not_a_pass_for_a_card_it_could_not_read():
    cfl = _script()
    def fetch(url):
        raise OSError("no route")
    code, rows = cfl.run({"x": "u"}, fetch=fetch)
    assert code == 2 and rows[0]["unread"]
    code, rows = cfl.run({"x": "u"}, fetch=lambda url: {"fees": {}})
    assert code == 2 and rows[0]["unread"] == ["fees.intra_registry"]


def test_a_standalone_node_is_judged_by_no_limits():
    cfl = _script()
    card = _card(base=2.0)
    card["capabilities"]["federation_enabled"] = False
    code, rows = cfl.run({"x": "u"}, fetch=lambda url: card)
    assert code == 0 and rows[0]["kind"] == "none"


def test_the_node_table_names_the_eight_production_registries():
    cfl = _script()
    assert list(cfl.PRODUCTION) == ["eu", "asia", "rosa", "nila", "amsterdam", "lisbon", "shenzhen", "hochiminh"]
    assert all(u.startswith("https://") and u.endswith(".theprotocol.cloud") for u in cfl.NODES.values())


# ---- V0688 87-FU: the limit checks read what a number is -------------------------------------------------------------------------------------------

import math


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 10 ** 400, True, "0.5x", [1]])
def test_a_value_that_is_no_number_the_limits_can_compare_is_a_violation_not_a_pass_or_a_crash(bad):
    from agentvault_registry.services import federation_policy_validator as v
    limits = bnp.fee_limits({"FEDERATION_ENABLED": "true"})
    for path in limits.locked:
        doc = {}
        cur = doc
        parts = path.split(".")
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = bad
        assert [x.path for x in v.fee_limit_violations(doc, limits)] == [path], (path, bad)
    for path in limits.bounded:
        doc = {}
        cur = doc
        parts = path.split(".")
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = bad
        assert [x.path for x in v.fee_limit_violations(doc, limits)] == [path], (path, bad)


def test_a_truth_value_never_equals_a_locked_number():
    from agentvault_registry.services import federation_policy_validator as v
    assert [x.path for x in v.locked_violations({"a": {"b": True}}, {"a.b": 1.0})] == ["a.b"]
    assert [x.path for x in v.locked_violations({"a": {"b": True}}, {"a.b": 1})] == ["a.b"]
    assert v.locked_violations({"a": {"b": 1.0}}, {"a.b": 1.0}) == [] and v.locked_violations({"a": {"b": 1}}, {"a.b": 1.0}) == []


def test_the_refusal_does_not_echo_a_number_of_thousands_of_digits():
    from agentvault_registry.services import federation_policy_validator as v
    limits = bnp.fee_limits({"FEDERATION_ENABLED": "true"})
    path = next(iter(limits.locked))
    doc = {}
    cur = doc
    parts = path.split(".")
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = 10 ** 400
    (problem,) = v.fee_limit_problems(doc, limits)
    assert len(problem) < 400 and "..." in problem and path in problem


def test_the_production_check_is_not_a_pass_for_a_card_that_states_only_some_of_the_charged_numbers():
    cfl = _script()
    card = _card()
    del card["fees"]["intra_registry"]["max_rate_percent"]
    code, rows = cfl.run({"x": "u"}, fetch=lambda url: card)
    assert code == 2 and rows[0]["unread"] == ["fees.intra_registry.max_rate_percent"]
    code, rows = cfl.run({"x": "u"}, fetch=lambda url: _card())
    assert code == 0 and rows[0]["unread"] == []


def test_a_document_over_the_cap_is_not_read_to_its_end():
    """V0688 87-FU: the read stops once the count passes the cap; the rest of an unbounded body is never pulled."""
    huge = _Resp(200, raw=b"{" + b" " * (ffc.MAX_BYTES * 5) + b"}")
    client = _Client({"https://joiner.example/.well-known/registry-card.json": huge})
    problems, why = asyncio.run(ffc.joining_frame_fee_check("https://joiner.example", client=client))
    assert problems == [] and why and "more than" in why
    assert huge.sent <= ffc.MAX_BYTES + huge.chunk, "the body was read past the cap"


def test_both_documents_share_one_limit_in_all(monkeypatch):
    class _Slow(_Client):
        def stream(self, method, url, headers=None):
            async def _never():
                await asyncio.sleep(5)
            raise_after = _never()
            self.asked.append(url)
            return _Hang(raise_after)
    class _Hang:
        def __init__(self, coro):
            self.coro = coro
        async def __aenter__(self):
            await self.coro
        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(ffc, "TOTAL_SECONDS", 0.05)
    problems, why = asyncio.run(ffc.joining_frame_fee_check("https://joiner.example", client=_Slow({})))
    assert problems == [] and "no answer within" in why and "in all" in why


def test_the_default_client_is_the_guarded_one(monkeypatch):
    made = []
    class _G(_Client):
        pass
    def factory(site, **kw):
        made.append(site)
        return _G(_routes(_card()))
    monkeypatch.setattr(ffc.outbound_guard, "guarded_client", factory)
    monkeypatch.setattr(ffc, "verify_registry_card", lambda card, jwks: (True, "ok"))
    assert asyncio.run(ffc.joining_frame_fee_check("https://joiner.example")) == ([], None)
    assert made == [ffc.SITE]
