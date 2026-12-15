"""V0685 85-WI part C (D6-393): the fee reads the policy document's velocity_scaling_factor and destination.

Both were declared, locked at 1.0 and "treasury_recycle" for a federated frame, published on the card, and read by no
charge path: the fee service read the two rates and nothing else. Now the factor multiplies the part of the rate above
the velocity threshold (still capped at max_rate_percent), the destination is read and recorded on each fee row, and
the validator refuses a destination no mover serves, with that reason, on every path that writes a policy.

The proof that a frame on today's numbers pays today's fees: GOLDEN below is 48 (fee, rate) pairs produced by the
UNMODIFIED fee service (AgentVault v0684/cut1 43a92ea8f), over two policies, three amounts and eight velocity indices
that straddle the 0.7 threshold; the new service must reproduce every one exactly. No network, no database.

Fix round (lead's review of 89f4a4b04): the reader survives every value the writer accepts (an integer too big for a float
made it raise, and its callers charge nothing when it raises), the rate never leaves the range between the two rates,
and on a FEDERATED frame the network's lock on the factor and the destination holds at write and at read. Most tests below
run as a standalone frame (FEDERATION_ENABLED=false), where the document's factor and destination are the frame's own
choice; the federated behaviour has its own section, and the golden fees are proven in both modes.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import types
from decimal import Decimal

import pytest

from agentvault_registry.core import base_network_params as bnp
from agentvault_registry.crud import crud_enforcement as ce
from agentvault_registry.services import frame_policy as fp
from agentvault_registry.services import registry_card_builder as rcb
from agentvault_registry.services import transaction_fee_service as tfs

VEL = [0.0, 0.3, 0.7, 0.7001, 0.75, 0.85, 0.95, 1.0]
AMT = ["100", "37.5", "0.000123"]
CUSTOM = {"transaction_fees": {"base_rate_percent": 1.0, "max_rate_percent": 4.0}}

# "<policy>|<amount>|<velocity index>": (fee, rate), from the unmodified fee service
GOLDEN = {
    'custom|0.000123|0.0': ('0.000001', 1.0),
    'custom|0.000123|0.3': ('0.000001', 1.0),
    'custom|0.000123|0.7': ('0.000001', 1.0),
    'custom|0.000123|0.7001': ('0.000001', 1.001),
    'custom|0.000123|0.75': ('0.000002', 1.5000000000000004),
    'custom|0.000123|0.85': ('0.000003', 2.5),
    'custom|0.000123|0.95': ('0.000004', 3.5),
    'custom|0.000123|1.0': ('0.000005', 4.0),
    'custom|100|0.0': ('1.000000', 1.0),
    'custom|100|0.3': ('1.000000', 1.0),
    'custom|100|0.7': ('1.000000', 1.0),
    'custom|100|0.7001': ('1.001000', 1.001),
    'custom|100|0.75': ('1.500000', 1.5000000000000004),
    'custom|100|0.85': ('2.500000', 2.5),
    'custom|100|0.95': ('3.500000', 3.5),
    'custom|100|1.0': ('4.000000', 4.0),
    'custom|37.5|0.0': ('0.375000', 1.0),
    'custom|37.5|0.3': ('0.375000', 1.0),
    'custom|37.5|0.7': ('0.375000', 1.0),
    'custom|37.5|0.7001': ('0.375375', 1.001),
    'custom|37.5|0.75': ('0.562500', 1.5000000000000004),
    'custom|37.5|0.85': ('0.937500', 2.5),
    'custom|37.5|0.95': ('1.312500', 3.5),
    'custom|37.5|1.0': ('1.500000', 4.0),
    'default|0.000123|0.0': ('0.000001', 0.5),
    'default|0.000123|0.3': ('0.000001', 0.5),
    'default|0.000123|0.7': ('0.000001', 0.5),
    'default|0.000123|0.7001': ('0.000001', 0.5014999999999998),
    'default|0.000123|0.75': ('0.000002', 1.2500000000000004),
    'default|0.000123|0.85': ('0.000003', 2.75),
    'default|0.000123|0.95': ('0.000005', 4.25),
    'default|0.000123|1.0': ('0.000006', 5.0),
    'default|100|0.0': ('0.500000', 0.5),
    'default|100|0.3': ('0.500000', 0.5),
    'default|100|0.7': ('0.500000', 0.5),
    'default|100|0.7001': ('0.501500', 0.5014999999999998),
    'default|100|0.75': ('1.250000', 1.2500000000000004),
    'default|100|0.85': ('2.750000', 2.75),
    'default|100|0.95': ('4.250000', 4.25),
    'default|100|1.0': ('5.000000', 5.0),
    'default|37.5|0.0': ('0.187500', 0.5),
    'default|37.5|0.3': ('0.187500', 0.5),
    'default|37.5|0.7': ('0.187500', 0.5),
    'default|37.5|0.7001': ('0.188062', 0.5014999999999998),
    'default|37.5|0.75': ('0.468750', 1.2500000000000004),
    'default|37.5|0.85': ('1.031250', 2.75),
    'default|37.5|0.95': ('1.593750', 4.25),
    'default|37.5|1.0': ('1.875000', 5.0),
}


@pytest.fixture(autouse=True)
def _standalone_frame(monkeypatch):
    """The default for this file: a frame that runs on its own. The federated tests set FEDERATION_ENABLED themselves."""
    monkeypatch.setenv("FEDERATION_ENABLED", "false")


@pytest.fixture(autouse=True)
def _forget_logged_fee_differences():
    """V0685 85-FL: the charge names a stored number that differs from the limit once per process; a test starts afresh."""
    tfs.reset_fee_limit_drift_log()
    yield
    tfs.reset_fee_limit_drift_log()


@pytest.fixture
def no_teg_layer(monkeypatch):
    """The fee block of the card asks the teg-layer over HTTP for the collector address; this file has no network."""
    async def _no_fee_config():
        return {}
    monkeypatch.setattr(rcb, "_fetch_fee_config", _no_fee_config)


def _policy_row(monkeypatch, doc):
    async def _active(db):
        return None if doc is None else types.SimpleNamespace(policy_json=doc, version=3)
    monkeypatch.setattr(ce, "get_active_policy", _active)


def _fees(**kw):
    block = {"base_rate_percent": 1.0, "max_rate_percent": 4.0}
    block.update(kw)
    return {"transaction_fees": block}


async def _rate(monkeypatch, doc, velocity, amount="100"):
    _policy_row(monkeypatch, doc)
    fee, rate = await tfs.TransactionFeeService().calculate_fee(None, Decimal(amount), velocity)
    return str(fee), rate


# ---------------------------------------------------------------------------------------------------------
# no change: a frame on today's numbers pays today's fees
# ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("federation", ["false", "true", ""])
async def test_every_fee_of_a_frame_on_todays_numbers_is_the_one_the_unmodified_service_charged(monkeypatch, federation):
    monkeypatch.setenv("FEDERATION_ENABLED", federation)      # standalone, federated, and unset (federated)
    for label, doc in (("default", None), ("custom", CUSTOM)):
        # V0685 85-FL: a federated frame is held to the network's rates, so a stored custom document charges the default
        # numbers there; a frame on its own still charges what its document says
        want_label = "default" if (label == "custom" and federation != "false") else label
        for amount in AMT:
            for v in VEL:
                got = await _rate(monkeypatch, doc, v, amount)
                assert got == GOLDEN[f"{want_label}|{amount}|{v}"], (label, amount, v, got)


@pytest.mark.parametrize("doc", [
    None,
    {"phase6": {"probe": True}},                                   # a row with no fee section
    {"transaction_fees": {"base_rate_percent": 0.5, "max_rate_percent": 5.0}},
    {"transaction_fees": {"base_rate_percent": 0.5, "max_rate_percent": 5.0, "velocity_scaling_factor": 1.0,
                          "destination": "treasury_recycle"}},       # the factory block written out
])
async def test_the_factory_numbers_in_any_spelling_charge_the_same(monkeypatch, doc):
    for v in VEL:
        assert await _rate(monkeypatch, doc, v) == GOLDEN[f"default|100|{v}"]


def test_the_factory_document_carries_the_numbers_the_service_defaults_to():
    f = ce.DEFAULT_POLICY_JSON["transaction_fees"]
    assert (f["base_rate_percent"], f["max_rate_percent"]) == (tfs.DEFAULT_BASE_RATE_PCT, tfs.DEFAULT_MAX_RATE_PCT)
    assert f["velocity_scaling_factor"] == tfs.DEFAULT_VELOCITY_SCALING_FACTOR == 1.0
    assert f["destination"] == tfs.FEE_DESTINATION == "treasury_recycle"
    assert fp.validate_document(copy.deepcopy(ce.DEFAULT_POLICY_JSON)) == []


# ---------------------------------------------------------------------------------------------------------
# the factor: it multiplies the rise above the threshold, both sides of 1.0, and the maximum still holds
# ---------------------------------------------------------------------------------------------------------

async def test_a_factor_below_one_softens_the_rise(monkeypatch):
    # base 1.0, max 4.0, velocity 1.0: the whole rise is 3.0 points; half of it is 1.5
    assert (await _rate(monkeypatch, _fees(velocity_scaling_factor=0.5), 1.0))[1] == pytest.approx(2.5)
    # velocity 0.85 is half way up (excess 0.5): 1.0 + 0.5 * 0.5 * 3.0
    assert (await _rate(monkeypatch, _fees(velocity_scaling_factor=0.5), 0.85))[1] == pytest.approx(1.75)


async def test_a_factor_above_one_sharpens_the_rise_and_the_maximum_still_holds(monkeypatch):
    # velocity 0.775 is a quarter of the way up; 2.0 makes it half: 1.0 + 0.5 * 3.0
    assert (await _rate(monkeypatch, _fees(velocity_scaling_factor=2.0), 0.775))[1] == pytest.approx(2.5)
    # 3.0 at a half rise would be 1.5 of the way: capped at the maximum
    assert (await _rate(monkeypatch, _fees(velocity_scaling_factor=3.0), 0.85))[1] == 4.0
    assert (await _rate(monkeypatch, _fees(velocity_scaling_factor=100.0), 0.75))[1] == 4.0


async def test_a_factor_of_zero_turns_the_rise_off(monkeypatch):
    for v in VEL:
        assert (await _rate(monkeypatch, _fees(velocity_scaling_factor=0), v))[1] == 1.0


async def test_the_factor_changes_nothing_at_or_below_the_threshold(monkeypatch):
    for factor in (0, 0.5, 2.0, 50.0):
        for v in (0.0, 0.3, 0.7):
            assert (await _rate(monkeypatch, _fees(velocity_scaling_factor=factor), v))[1] == 1.0


async def test_the_fee_amount_follows_the_factored_rate(monkeypatch):
    fee, rate = await _rate(monkeypatch, _fees(velocity_scaling_factor=0.5), 1.0, amount="200")
    assert rate == pytest.approx(2.5) and fee == "5.000000"


@pytest.mark.parametrize("bad", [-1, -0.001, "2", True, False, float("nan"), float("inf"), [1.0], {"x": 1}])
async def test_a_factor_that_is_not_a_number_of_zero_or_more_is_charged_as_the_default(monkeypatch, bad, caplog):
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        got = await _rate(monkeypatch, _fees(velocity_scaling_factor=bad), 1.0)
    assert got == (await _rate(monkeypatch, _fees(), 1.0))
    assert "velocity_scaling_factor" in caplog.text


async def test_a_stored_null_factor_is_unset(monkeypatch):
    assert await _rate(monkeypatch, _fees(velocity_scaling_factor=None), 1.0) == await _rate(monkeypatch, _fees(), 1.0)


# ---------------------------------------------------------------------------------------------------------
# the destination: read, recorded, and refused at write when no mover serves it
# ---------------------------------------------------------------------------------------------------------

class _Result:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _DB:
    def __init__(self):
        self.added = []

    async def execute(self, stmt):
        return _Result(types.SimpleNamespace(did="did:a:sender"))

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        return None


def _service(velocity):
    svc = tfs.TransactionFeeService()

    async def _vel(db, did):
        return velocity

    async def _treasury():
        return None
    svc._get_velocity_index, svc._get_treasury_did = _vel, _treasury
    return svc


async def test_the_audit_row_records_the_destination_the_fee_moved_to(monkeypatch):
    _policy_row(monkeypatch, _fees(destination="treasury_recycle"))
    db = _DB()
    fee, rate, rec = await _service(0.0).apply_fee(db, "tx1", "did:a:sender", Decimal("100"))
    assert rec is db.added[0] and rec.destination == "treasury_recycle" and fee == Decimal("1.000000")


async def test_the_destination_is_read_from_the_document_not_written_as_a_literal(monkeypatch):
    """With one mover the two readings give the same word. A second mover is what tells them apart, so this adds one
    the way a future release would (the validator's list, the service's list) and watches the row follow the document."""
    monkeypatch.setattr(ce, "FEE_DESTINATIONS", ("treasury_recycle", "fee_pool"))
    monkeypatch.setattr(tfs, "FEE_DESTINATIONS", ("treasury_recycle", "fee_pool"))
    _policy_row(monkeypatch, _fees(destination="fee_pool"))
    db = _DB()
    _, _, rec = await _service(0.0).apply_fee(db, "tx1", "did:a:sender", Decimal("100"))
    assert rec.destination == "fee_pool"


async def test_a_stored_destination_with_no_mover_is_recorded_as_where_the_fee_really_went(monkeypatch, caplog):
    _policy_row(monkeypatch, _fees(destination="burn"))    # a row written before the validator refused it
    db = _DB()
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        _, _, rec = await _service(0.0).apply_fee(db, "tx1", "did:a:sender", Decimal("100"))
    assert rec.destination == "treasury_recycle" and "has no mover" in caplog.text


async def test_the_audit_row_and_the_quoted_fee_use_the_same_factored_rate(monkeypatch):
    _policy_row(monkeypatch, _fees(velocity_scaling_factor=0.5))
    svc = _service(1.0)
    quoted_fee, quoted_rate = await svc.get_fee_for_transfer(_DB(), "did:a:sender", Decimal("200"))
    fee, rate, rec = await svc.apply_fee(_DB(), "tx1", "did:a:sender", Decimal("200"))
    assert (quoted_fee, quoted_rate) == (fee, rate) == (Decimal("5.000000"), pytest.approx(2.5))
    assert rec.fee_rate_percent == pytest.approx(2.5) and rec.velocity_index == 1.0


def test_a_document_naming_a_destination_with_no_mover_is_refused_with_the_reason():
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["destination"] = "burn"
    for problems in (ce.validate_policy_json(doc), fp.validate_document(doc)):
        msg = [p for p in problems if "destination" in p]
        assert msg and "'burn'" in msg[0] and "no mover" in msg[0] and "treasury_recycle" in msg[0], problems


async def test_the_policy_write_path_refuses_it_too():
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["destination"] = "burn"
    with pytest.raises(ValueError, match="no mover"):
        await ce.update_policy(None, doc, "tester")


@pytest.mark.parametrize("bad", [-1, "2", True, float("nan"), float("inf")])
def test_a_factor_that_is_not_a_number_of_zero_or_more_is_refused_at_write(bad):
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["velocity_scaling_factor"] = bad
    assert any("velocity_scaling_factor" in p for p in fp.validate_document(doc))


@pytest.mark.parametrize("ok", [0, 0.0, 0.25, 1, 1.0, 2.5, 100])
def test_a_factor_of_zero_or_more_is_accepted_at_write(ok):
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["velocity_scaling_factor"] = ok
    assert fp.validate_document(doc) == []


def test_a_null_destination_and_a_null_factor_are_unset_not_refused():
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["velocity_scaling_factor"] = None
    doc["transaction_fees"]["destination"] = None
    assert ce.validate_policy_json(doc) == []


def test_a_fee_section_that_is_not_an_object_is_refused():
    assert any("transaction_fees must be an object" in p for p in ce.validate_policy_json({"transaction_fees": [1]}))


# ---------------------------------------------------------------------------------------------------------
# what a frame states: the rate route and the card say what is charged
# ---------------------------------------------------------------------------------------------------------

async def test_the_current_rate_states_the_factor_and_destination_as_charged(monkeypatch):
    _policy_row(monkeypatch, _fees(velocity_scaling_factor=0.5))
    got = await tfs.TransactionFeeService().get_current_rate(None)
    assert got["velocity_scaling_factor"] == 0.5 and got["destination"] == "treasury_recycle"
    assert (got["base_rate_percent"], got["max_rate_percent"]) == (1.0, 4.0)


async def test_the_card_states_the_charged_factor_and_the_factory_card_block_is_unchanged(monkeypatch, no_teg_layer):
    _policy_row(monkeypatch, _fees(velocity_scaling_factor=0.5))
    blk = await rcb._build_fees_block(await rcb._charged_intra_rates(db=None))
    assert blk["intra_registry"]["velocity_scaling_factor"] == 0.5
    assert blk["intra_registry"]["destination"] == "treasury_recycle"
    # a frame on the factory numbers: the block is what the card published before this order
    _policy_row(monkeypatch, None)
    blk = await rcb._build_fees_block(await rcb._charged_intra_rates(db=None))
    before = await rcb._build_fees_block()                    # no charged numbers passed: the locked-set reading
    assert blk["intra_registry"] == before["intra_registry"]
    assert blk["intra_registry"]["velocity_scaling_factor"] == 1.0


# =========================================================================================================
# FIX ROUND F1: the reader survives every value the writer accepts, and charges the default for the rest
# =========================================================================================================

HUGE = [10 ** 400, -(10 ** 400), 10 ** 309, 2 * 10 ** 308, 10 ** 30, 1.7976931348623157e308, 5e-324, 1e-300, 2 ** 1024]


def _accepts(doc) -> bool:
    return not any("transaction_fees" in p for p in ce.validate_policy_json(doc))


async def _charged_on_100(monkeypatch, doc, velocity=1.0):
    _policy_row(monkeypatch, doc)
    svc = _service(velocity)
    fee, rate = await svc.get_fee_for_transfer(_DB(), "did:a:sender", Decimal("100"))
    return fee, rate


@pytest.mark.parametrize("big", HUGE)
async def test_the_reader_survives_every_factor_the_writer_accepts_and_the_fee_is_never_free(monkeypatch, big):
    doc = _fees(velocity_scaling_factor=big)
    _policy_row(monkeypatch, doc)
    pol = await tfs.TransactionFeeService()._load_fee_policy(None)      # must not raise, whatever the writer said
    if _accepts(doc):
        assert pol.velocity_scaling_factor == float(big)
    else:
        assert pol.velocity_scaling_factor == tfs.DEFAULT_VELOCITY_SCALING_FACTOR
    fee, rate = await _charged_on_100(monkeypatch, doc)
    assert fee > 0 and 1.0 <= rate <= 4.0, (fee, rate)


async def test_an_integer_too_big_for_a_float_is_refused_at_write_and_read_as_the_default(monkeypatch, caplog):
    doc = _fees(velocity_scaling_factor=10 ** 400)
    assert not _accepts(doc)
    full = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    full["transaction_fees"]["velocity_scaling_factor"] = 10 ** 400
    assert any("velocity_scaling_factor" in p for p in fp.validate_document(full))
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        assert await _rate(monkeypatch, doc, 1.0) == await _rate(monkeypatch, _fees(), 1.0)
    assert "velocity_scaling_factor" in caplog.text


async def test_every_reading_surface_survives_the_value_that_used_to_raise(monkeypatch):
    """The fee route, the audit row, the quote and the card all read the same policy: none of them raises."""
    doc = _fees(velocity_scaling_factor=10 ** 400)
    _policy_row(monkeypatch, doc)
    svc = _service(1.0)
    cur = await svc.get_current_rate(None)
    assert cur["velocity_scaling_factor"] == 1.0 and cur["max_rate_percent"] == 4.0
    fee, rate, rec = await svc.apply_fee(_DB(), "tx1", "did:a:sender", Decimal("100"))
    assert fee > 0 and rec is not None
    assert (await rcb._charged_intra_rates(db=None))["velocity_scaling_factor"] == 1.0


@pytest.mark.parametrize("bad", [-1, -0.5, "x", None, True, 10 ** 400, float("nan"), float("inf"), [1], {"a": 1}])
async def test_a_rate_the_fee_cannot_use_is_charged_as_the_default_pair_never_as_free(monkeypatch, bad, caplog):
    for key in ("base_rate_percent", "max_rate_percent"):
        doc = {"transaction_fees": {"base_rate_percent": 1.0, "max_rate_percent": 4.0, key: bad}}
        with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
            fee, rate = await _charged_on_100(monkeypatch, doc, velocity=0.0)
        assert fee > 0 and rate == tfs.DEFAULT_BASE_RATE_PCT, (key, bad, fee, rate)
        assert not _accepts(doc) or bad is None


async def test_a_rate_written_as_a_numeric_string_is_still_read_as_it_always_was(monkeypatch):
    doc = {"transaction_fees": {"base_rate_percent": "1.0", "max_rate_percent": "4.0"}}
    assert await _rate(monkeypatch, doc, 1.0) == ("4.000000", 4.0)


@pytest.mark.parametrize("bad", [-1, -0.001, "1", True, 10 ** 400, float("nan"), float("inf")])
def test_a_rate_that_is_not_a_finite_number_of_zero_or_more_is_refused_at_write(bad):
    for key in ("base_rate_percent", "max_rate_percent"):
        doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
        doc["transaction_fees"][key] = bad
        assert any(key in p for p in fp.validate_document(doc)), (key, bad)


# =========================================================================================================
# FIX ROUND F2: the rate never leaves the range between the two rates; the writer refuses a maximum under the base
# =========================================================================================================

async def test_a_maximum_under_the_base_with_a_big_factor_charges_what_it_charged_before(monkeypatch):
    """base 5, max 1, factor 10, velocity 1.0 was a rate of -35 and a fee of 0; the old service charged 1.000000."""
    doc = {"transaction_fees": {"base_rate_percent": 5.0, "max_rate_percent": 1.0, "velocity_scaling_factor": 10}}
    assert await _rate(monkeypatch, doc, 1.0) == ("1.000000", 1.0)
    for v in VEL:
        assert await _rate(monkeypatch, doc, v) == ("1.000000", 1.0), v


def test_a_maximum_under_the_base_is_refused_at_write_with_the_reason():
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"].update(base_rate_percent=5.0, max_rate_percent=1.0)
    for problems in (ce.validate_policy_json(doc), fp.validate_document(doc)):
        msg = [p for p in problems if "max_rate_percent" in p]
        assert msg and "below" in msg[0] and "base_rate_percent" in msg[0], problems


def test_equal_rates_and_a_zero_base_are_accepted_at_write():
    for base, mx in ((2.0, 2.0), (0, 0), (0, 5.0), (0.0, 100)):
        doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
        doc["transaction_fees"].update(base_rate_percent=base, max_rate_percent=mx)
        assert fp.validate_document(doc) == [], (base, mx)


async def test_whatever_the_numbers_the_rate_stays_between_the_two_rates_and_the_fee_is_not_negative(monkeypatch):
    svc = tfs.TransactionFeeService()
    bases = [0.0, 0.5, 1.0, 5.0]
    maxes = [0.0, 1.0, 4.0, 5.0, 100.0]
    factors = [0.0, 0.25, 1.0, 3.0, 10.0, 1e12, 1.7976931348623157e308]
    for base in bases:
        for mx in maxes:
            for factor in factors:
                pol = tfs.FeePolicy(base_rate_pct=base, max_rate_pct=mx, velocity_scaling_factor=factor)
                for v in VEL:
                    fee, rate = await svc.calculate_fee(None, Decimal("100"), v, policy=pol)
                    lo, hi = min(base, mx), max(base, mx)
                    assert lo <= rate <= hi, (base, mx, factor, v, rate)
                    assert fee >= 0 and rate == rate, (base, mx, factor, v, fee)


async def test_a_factor_near_the_top_of_a_float_over_equal_rates_is_the_rate_not_nan(monkeypatch):
    pol = tfs.FeePolicy(base_rate_pct=2.0, max_rate_pct=2.0, velocity_scaling_factor=1.7976931348623157e308)
    fee, rate = await tfs.TransactionFeeService().calculate_fee(None, Decimal("100"), 1.0, policy=pol)
    assert rate == 2.0 and fee == Decimal("2.000000")


# =========================================================================================================
# FIX ROUND F3: on a federated frame the network's lock on the factor and the destination holds, at write and at read
# =========================================================================================================

@pytest.fixture(params=["true", ""], ids=["federation true", "federation unset"])
def federated(monkeypatch, request):
    monkeypatch.setenv("FEDERATION_ENABLED", request.param)


@pytest.mark.parametrize("value", ["false", "0", "no", "off", "False", " NO ", "garbage"])
def test_a_frame_that_says_it_does_not_federate_is_standalone(monkeypatch, value):
    monkeypatch.setenv("FEDERATION_ENABLED", value)
    assert bnp.is_federated_frame() is False


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", "TRUE", " yes ", ""])
def test_every_other_frame_is_federated_and_the_unset_variable_is_federated(monkeypatch, value):
    monkeypatch.setenv("FEDERATION_ENABLED", value)
    assert bnp.is_federated_frame() is True
    monkeypatch.delenv("FEDERATION_ENABLED")
    assert bnp.is_federated_frame() is True


@pytest.mark.parametrize("value", ["false", "0", "no", "off", "True", "1", "yes", "on", "", "garbage", " NO "])
def test_the_frame_decides_it_is_federated_exactly_as_its_card_publishes_it(monkeypatch, value):
    monkeypatch.setenv("FEDERATION_ENABLED", value)
    assert bnp.is_federated_frame() is rcb._env_bool("FEDERATION_ENABLED", True)


@pytest.mark.parametrize("stored", [0, 0.5, 2.0, 5, 100.0, 1e-9 * 1000])
async def test_a_federated_frame_charges_the_locked_factor_whatever_the_stored_row_says(monkeypatch, federated, stored, caplog):
    locked = await _rate(monkeypatch, _fees(), 1.0)
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        got = await _rate(monkeypatch, _fees(velocity_scaling_factor=stored), 1.0)
        got_mid = await _rate(monkeypatch, _fees(velocity_scaling_factor=stored), 0.85)
    assert got == locked == ("5.000000", 5.0)      # the network's maximum: the stored 4.0 is not charged either (85-FL)
    assert got_mid == await _rate(monkeypatch, _fees(), 0.85)
    if stored != 1.0:
        assert "locked by the network" in caplog.text and "velocity_scaling_factor" in caplog.text


async def test_a_federated_frame_with_the_locked_factor_stored_charges_without_a_warning(monkeypatch, federated, caplog):
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        net = {"base_rate_percent": 0.5, "max_rate_percent": 5.0}
        await _rate(monkeypatch, _fees(velocity_scaling_factor=1.0, destination="treasury_recycle", **net), 1.0)
        await _rate(monkeypatch, _fees(velocity_scaling_factor=1, **net), 1.0)
    assert caplog.text == ""


async def test_a_federated_frame_records_the_locked_destination_even_where_a_second_mover_exists(monkeypatch, federated, caplog):
    monkeypatch.setattr(ce, "FEE_DESTINATIONS", ("treasury_recycle", "fee_pool"))
    monkeypatch.setattr(tfs, "FEE_DESTINATIONS", ("treasury_recycle", "fee_pool"))
    _policy_row(monkeypatch, _fees(destination="fee_pool"))
    db = _DB()
    with caplog.at_level(logging.WARNING, logger=tfs.logger.name):
        _, _, rec = await _service(0.0).apply_fee(db, "tx1", "did:a:sender", Decimal("100"))
    assert rec.destination == "treasury_recycle"
    assert "destination" in caplog.text and "locked by the network" in caplog.text and "fee_pool" in caplog.text
    # a frame on its own can send it where it chooses, among the destinations that have a mover
    monkeypatch.setenv("FEDERATION_ENABLED", "false")
    db = _DB()
    _, _, rec = await _service(0.0).apply_fee(db, "tx2", "did:a:sender", Decimal("100"))
    assert rec.destination == "fee_pool"


async def test_a_federated_frame_states_what_it_charges_on_the_rate_route_and_the_card(monkeypatch, federated, no_teg_layer):
    _policy_row(monkeypatch, _fees(velocity_scaling_factor=0.25))
    cur = await tfs.TransactionFeeService().get_current_rate(None)
    assert cur["velocity_scaling_factor"] == 1.0 and cur["destination"] == "treasury_recycle"
    assert cur["note"].endswith("rising to the maximum at 1.0.")
    blk = await rcb._build_fees_block(await rcb._charged_intra_rates(db=None))
    assert blk["intra_registry"]["velocity_scaling_factor"] == 1.0


def test_the_defaults_the_reader_falls_back_to_are_the_values_the_network_locks():
    """The unreadable-row path returns the defaults without asking the lock: this is what makes that right."""
    assert tfs.DEFAULT_VELOCITY_SCALING_FACTOR == bnp.LOCKED_PARAMS["transaction_fees.velocity_scaling_factor"]
    assert tfs.FEE_DESTINATION == bnp.LOCKED_PARAMS["transaction_fees.destination"]


async def test_a_federated_frame_whose_row_cannot_be_read_charges_the_locked_numbers(monkeypatch, federated):
    async def _boom(db):
        raise RuntimeError("the policy table is unreadable")
    monkeypatch.setattr(ce, "get_active_policy", _boom)
    pol = await tfs.TransactionFeeService()._load_fee_policy(None)
    assert pol == tfs.FeePolicy() and pol.velocity_scaling_factor == 1.0


@pytest.mark.parametrize("bad", [0, 0.5, 2.0, 100])
def test_a_federated_frame_refuses_a_factor_that_is_not_the_locked_one_at_write(federated, bad):
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["velocity_scaling_factor"] = bad
    for problems in (ce.validate_policy_json(doc), fp.validate_document(doc)):
        msg = [p for p in problems if "velocity_scaling_factor" in p]
        assert msg and "locked by the network" in msg[0] and "federated" in msg[0], problems


@pytest.mark.parametrize("ok", [1, 1.0, None])
def test_a_federated_frame_accepts_the_locked_factor_and_an_unset_one_at_write(federated, ok):
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["velocity_scaling_factor"] = ok
    assert fp.validate_document(doc) == []


def test_a_federated_frame_refuses_a_destination_that_is_not_the_locked_one_at_write(federated, monkeypatch):
    monkeypatch.setattr(ce, "FEE_DESTINATIONS", ("treasury_recycle", "fee_pool"))
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["destination"] = "fee_pool"       # a mover exists, the network still locks the frame to one
    msg = [p for p in ce.validate_policy_json(doc) if "destination" in p]
    assert msg and "locked by the network" in msg[0] and "treasury_recycle" in msg[0], msg
    monkeypatch.setenv("FEDERATION_ENABLED", "false")
    assert ce.validate_policy_json(doc) == []


def test_the_policy_write_path_refuses_a_locked_value_on_a_federated_frame(federated):
    import asyncio as _a
    doc = copy.deepcopy(ce.DEFAULT_POLICY_JSON)
    doc["transaction_fees"]["velocity_scaling_factor"] = 0
    with pytest.raises(ValueError, match="locked by the network"):
        _a.run(ce.update_policy(None, doc, "tester"))


def test_the_lock_covers_exactly_the_five_settings_the_fee_and_the_engine_read():
    assert set(bnp.FRAME_LOCKED_PATHS) == {
        "transaction_fees.velocity_scaling_factor", "transaction_fees.destination",
        "reputation.eigentrust.teleportation_alpha", "reputation.eigentrust.epoch_decay",
        "reputation.eigentrust.volume_weight_exponent"}
    assert set(bnp.FRAME_LOCKED_PATHS) <= set(bnp.LOCKED_PARAMS)


# the note on the rate route says what this frame's factor does
@pytest.mark.parametrize("factor,expect", [
    (1.0, "the base rate up to 0.7, rising to the maximum at 1.0."),
    (0, "turns the rise off, so every transfer pays the base rate."),
    (2.0, "reaching the maximum at a velocity index of 0.85, which the rate never passes."),
    (0.5, "to 2.5 percent at 1.0, which is under the maximum of 4."),
])
async def test_the_rate_note_is_true_for_the_factor_the_frame_charges(monkeypatch, factor, expect):
    _policy_row(monkeypatch, _fees(velocity_scaling_factor=factor))
    note = (await tfs.TransactionFeeService().get_current_rate(None))["note"]
    assert expect in note, note
    if factor not in (1.0, 1, 0):
        assert "velocity factor" in note and f"{factor:g} times" in note


async def test_the_rate_note_at_the_locked_factor_is_the_sentence_the_route_always_carried(monkeypatch):
    _policy_row(monkeypatch, None)
    note = (await tfs.TransactionFeeService().get_current_rate(None))["note"]
    assert note == ("The rate a transfer pays depends on its sender's velocity index (0 for most senders): the base "
                    "rate up to 0.7, rising to the maximum at 1.0.")
