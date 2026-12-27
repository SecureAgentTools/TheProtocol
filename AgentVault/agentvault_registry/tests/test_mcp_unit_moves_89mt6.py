"""89-MT6: the judge of a tool that moves units. Every way the call can be wrong turns it red."""
from decimal import Decimal

import pytest

from agentvault_registry.api_tests.contracts import unit_moves as um

A, B, T = "did:x:aaaaaaaa", "did:x:bbbbbbbb", "did:x:teg_system_treasury"
D = Decimal


def _event(key, source, target, amount, event=um.TRANSFER, **data):
    return {"id": key, "event_type": event, "aggregate_id": source,
            "data": {"from": source, "to": target, "amount": amount, "transaction_id": "tx-" + key, **data}}


def _snap(a="10", b="0", held_a="0", held_b="0", events=(), ledger_a=None):
    return um.Snapshot(registry={A: D(a), B: D(b)}, ledger={A: D(ledger_a or a), B: D(b)},
                       held={A: D(held_a), B: D(held_b)}, events=um.money_events(events, (A, B)))


PAY = {"moves": {A: D("-3"), B: D("3")}, "legs": [um.Leg(A, B, D("3"))]}
OLD = _event("0", T, A, "10")


def test_a_payment_that_is_right_is_not_complained_about():
    after = _snap("7", "3", events=[OLD, _event("1", A, B, "3.000000000000000000")])
    assert um.judge(_snap(events=[OLD]), after, **PAY) is None
    assert um.settled(after, _snap(events=[OLD]), **PAY)


@pytest.mark.parametrize("after, says", [
    (dict(a="7.0000000001", b="3"), "the registry's balance"),
    (dict(a="7", b="3.0000000001"), "of …bbbbbbbb moved"),
    (dict(a="7", b="3", ledger_a="10"), "the ledger's projection of …aaaaaaaa moved 0, not -3"),
    (dict(a="7", b="3", held_b="1"), "the held units of …bbbbbbbb moved 1, not 0"),
])
def test_one_digit_or_one_side_off_is_a_fault(after, says):
    got = um.judge(_snap(), _snap(events=[_event("1", A, B, "3")], **after), **PAY)
    assert got and says in got


@pytest.mark.parametrize("events, says", [
    ([], "no event says TokensTransferred …aaaaaaaa -> …bbbbbbbb 3"),
    ([_event("1", A, B, "2.9999999999")], "an event nobody asked for"),
    ([_event("1", B, A, "3")], "no event says"),
    ([_event("1", A, B, "3"), _event("2", A, B, "3")], "an event nobody asked for"),
    ([_event("1", A, B, "3"), _event("2", T, B, "1", event="TokensIssued")], "an event nobody asked for: TokensIssued"),
])
def test_the_events_have_to_be_the_legs_of_the_call_and_no_others(events, says):
    got = um.judge(_snap(), _snap("7", "3", events=events), **PAY)
    assert got and says in got


def test_a_refusal_is_judged_as_nothing_moved():
    nothing = {"moves": {}}
    assert um.judge(_snap(events=[OLD]), _snap(events=[OLD]), **nothing) is None
    assert um.judge(_snap(), _snap("9", events=[_event("1", A, T, "1")]), **nothing)


def test_a_leg_to_the_treasury_is_not_answered_by_a_leg_to_a_party():
    deposit = {"moves": {A: D("-1")}, "legs": [um.Leg(A, None, D("1"))]}
    assert um.judge(_snap(), _snap("9", events=[_event("1", A, T, "1")]), **deposit) is None
    got = um.judge(_snap(), _snap("9", events=[_event("1", A, B, "1")]), **deposit)
    assert got and "no event says" in got


def test_a_lock_moves_units_from_the_balance_to_the_held():
    lock = {"id": "9", "event_type": "TokensStaked", "aggregate_id": A, "data": {"agent_id": A, "amount": "4"}}
    wanted = {"moves": {A: D("-4")}, "holds": {A: D("4")}, "legs": [um.Leg(A, None, D("4"), "TokensStaked")]}
    assert um.judge(_snap(), _snap("6", held_a="4", events=[lock]), **wanted) is None
    assert um.judge(_snap(), _snap("6", events=[lock]), **wanted)           # spendable fell and nothing is held


def test_a_read_that_failed_is_named_and_is_not_settled():
    after = _snap("7", "3")
    after.ledger[B] = None
    assert "the ledger's projection of …bbbbbbbb" in after.unread()
    assert not um.settled(after, _snap(), **PAY)
    blind = _snap("7", "3")
    blind.events = None
    assert blind.unread() == "the event store" and not um.settled(blind, _snap(), **PAY)


def test_money_events_keeps_only_what_moves_units_of_a_party():
    rows = [OLD, _event("1", T, "did:x:other", "5"), {"id": "2", "event_type": "AgentCreated", "data": {"agent_id": A}},
            "text", _event("3", A, B, "not a number")]
    assert list(um.money_events(rows, (A, B))) == ["0"]


def test_an_event_that_only_speaks_about_units_is_no_move():
    """A payment authorization is filed under its payer with an amount, and nothing moves."""
    said = {"id": "9", "event_type": "A2APaymentAuthorized", "aggregate_id": A,
            "data": {"token_id": "t", "caller_did": A, "target_agent_did": B, "amount": "0.25"}}
    assert um.money_events([said], (A, B)) == {}
    assert um.judge(_snap(), _snap(events=[said]), moves={}) is None


def test_a_move_under_its_newer_name_is_still_that_move():
    after = _snap("7", "3", events=[OLD, _event("1", A, B, "3", event="UnitsTransferred")])
    assert um.judge(_snap(events=[OLD]), after, **PAY) is None


def test_the_fee_is_the_registrys_rounding():
    assert um.fee_of("10", 250) == D("0.25") and um.fee_of("0.01", 250) == D("0.00025")
    assert um.fee_of("1", 0) == 0 and um.fee_of("0.0000000007", 250) == D("0.0000000000")


FEES = "teg:system:fee_collector"
PAID = {"moves": {B: D("3")}, "legs": [um.Leg(None, B, D("3"))]}


def test_a_payment_from_outside_may_come_from_two_accounts():
    split = [_event("1", FEES, B, "0.75"), _event("2", T, B, "2.25")]
    assert um.judge(_snap(), _snap(b="3", events=split), **PAID) is None
    both = {"moves": {B: D("4")}, "legs": [um.Leg(None, B, D("3")), um.Leg(None, B, D("1"))]}
    assert um.judge(_snap(), _snap(b="4", events=split + [_event("3", T, B, "1")]), **both) is None


@pytest.mark.parametrize("events", [
    [_event("1", FEES, B, "0.75"), _event("2", T, B, "2.2499999999")],          # the parts do not make the whole
    [_event("1", T, B, "3"), _event("2", T, B, "1")],                           # one payment more than asked for
    [_event("1", A, B, "3")],                                                   # from a party of the run, not from outside
])
def test_a_split_payment_that_does_not_add_up_is_a_fault(events):
    assert um.judge(_snap(), _snap(b="3", events=events), **PAID)
