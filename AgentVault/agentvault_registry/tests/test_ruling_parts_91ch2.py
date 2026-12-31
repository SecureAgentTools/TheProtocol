"""V0691 91-CH2: what a ruling does to each part of a contract (services/ruling_parts, the rules alone): the table of who gets which part, the
dates of a contract that goes on, and the new deadline a ruler may name."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.services import ruling_parts as rp
from agentvault_registry.services.contract_settlement import whole_pct

NOW = dt.datetime(2027, 1, 10, 12, tzinfo=dt.timezone.utc)
DAY = dt.timedelta(days=1)
PARTS = [{"seq": 1, "title": "refused", "amount": Decimal("50.0000000000"), "status": "rejected"},
         {"seq": 2, "title": "waits", "amount": Decimal("30"), "status": "submitted"},
         {"seq": 3, "title": "not begun", "amount": Decimal("20"), "status": "pending"}]
BACK = [("payer", "back")] * 3
ENDS = [("worker", "paid"), ("worker", "paid"), ("payer", "back")]
GOES_ON = [("worker", "paid"), ("stays", "handed_in"), ("stays", "in_work")]


@pytest.mark.parametrize("ruling, client_complains, goes_on, said, expected", [
    ("IN_FAVOR_OF_COMPLAINANT", True, None, None, BACK),
    ("IN_FAVOR_OF_DEFENDANT", False, None, None, BACK),
    ("IN_FAVOR_OF_DEFENDANT", True, None, None, ENDS),
    ("IN_FAVOR_OF_COMPLAINANT", False, True, None, ENDS),      # a ruling for a side ends the contract whatever `goes_on` says
    ("DISMISSED", True, None, True, GOES_ON),
    ("DISMISSED", False, None, True, GOES_ON),                 # whoever complained
    ("DISMISSED", True, False, False, ENDS),
    ("DISMISSED", False, False, False, ENDS),
])
def test_the_table_of_who_gets_which_part(ruling, client_complains, goes_on, said, expected):
    out = rp.judged(PARTS, ruling=ruling, complainant_is_client=client_complains, goes_on=goes_on)
    assert out["goes_on"] is said
    assert [(p["goes"], p["becomes"]) for p in out["parts"]] == expected
    assert [p["state"] for p in out["parts"]] == ["rejected", "handed_in", "never_begun"]
    assert [p["amount"] for p in out["parts"]] == ["50", "30", "20"]


@pytest.mark.parametrize("ruling", ["IN_FAVOR_OF_COMPLAINANT", "IN_FAVOR_OF_DEFENDANT", "DISMISSED"])
@pytest.mark.parametrize("client_complains", [True, False])
@pytest.mark.parametrize("goes_on", [True, False])
def test_no_ruling_pays_a_part_that_was_never_begun(ruling, client_complains, goes_on):
    out = rp.judged(PARTS, ruling=ruling, complainant_is_client=client_complains, goes_on=goes_on)
    assert [p["goes"] for p in out["parts"] if p["state"] == "never_begun"] != ["worker"]


def test_the_sums_and_the_base_of_a_percent():
    out = rp.judged(PARTS, ruling="DISMISSED", complainant_is_client=True, goes_on=True)
    assert rp.total(out["parts"], "worker") == Decimal("50") and rp.total(out["parts"], "stays") == Decimal("50")
    assert rp.handed_in_total(PARTS) == Decimal("80")
    assert rp.handed_in_total(PARTS[2:]) == Decimal("0")


def test_a_percent_is_named_only_where_it_says_all_or_nothing():
    assert (whole_pct(Decimal("100"), Decimal("0")), whole_pct(Decimal("100"), Decimal("100")), whole_pct(Decimal("100"), Decimal("50"))) == (0, 100, None)


def _rows(*due):
    return [{"seq": i + 1, "due_at": d} for i, d in enumerate(due)]


def test_the_dates_move_by_the_days_of_the_dispute():
    out = rp.moved(deadline=NOW + 5 * DAY, rows=_rows(NOW + DAY, NOW + 4 * DAY, None), staying=[2, 3], since=NOW - 3 * DAY, now=NOW, until=None)
    assert out["needs_until"] is False and out["deadline"] == {"from": NOW + 5 * DAY, "to": NOW + 8 * DAY}
    assert out["dates"] == [{"seq": 2, "from": NOW + 4 * DAY, "to": NOW + 7 * DAY}], "a part that is paid moves no date"


def test_a_deadline_that_had_passed_before_the_dispute_asks_for_a_new_one():
    args = dict(deadline=NOW - 4 * DAY, rows=_rows(NOW - 4 * DAY), staying=[1], since=NOW - 2 * DAY, now=NOW)
    out = rp.moved(**args, until=None)
    assert out["needs_until"] is True and out["deadline"]["to"] is None
    named = rp.moved(**args, until=NOW + 10 * DAY)
    assert named["needs_until"] is True and named["deadline"]["to"] == NOW + 10 * DAY
    assert named["dates"] == [{"seq": 1, "from": NOW - 4 * DAY, "to": NOW - 2 * DAY}]


def test_a_part_never_ends_up_after_the_deadline_and_a_contract_without_one_needs_none():
    out = rp.moved(deadline=NOW + 5 * DAY, rows=_rows(NOW + 9 * DAY), staying=[1], since=NOW - DAY, now=NOW, until=None)
    assert out["dates"][0]["to"] == NOW + 6 * DAY
    free = rp.moved(deadline=None, rows=_rows(NOW), staying=[1], since=NOW - DAY, now=NOW, until=NOW + 5 * DAY)
    assert free["needs_until"] is False and free["deadline"] == {"from": None, "to": None} and free["dates"][0]["to"] == NOW + DAY


def test_the_new_deadline_is_a_time_with_a_zone_between_a_day_and_ninety_ahead():
    assert rp.named_until(None, NOW) is None
    assert rp.named_until("2027-01-20T12:00:00Z", NOW) == NOW + 10 * DAY
    assert rp.named_until(NOW + DAY, NOW) == NOW + DAY
    for bad in ("soon", "2027-01-20T12:00:00", NOW + dt.timedelta(hours=23), NOW + 91 * DAY, NOW - DAY):
        with pytest.raises(HTTPException) as e:
            rp.named_until(bad, NOW)
        assert e.value.status_code == 422, bad


def test_a_side_of_a_ruling():
    assert rp.side_of("DISMISSED", True) is None
    assert (rp.side_of("IN_FAVOR_OF_COMPLAINANT", True), rp.side_of("IN_FAVOR_OF_COMPLAINANT", False)) == ("payer", "worker")
    assert (rp.side_of("IN_FAVOR_OF_DEFENDANT", True), rp.side_of("IN_FAVOR_OF_DEFENDANT", False)) == ("worker", "payer")
