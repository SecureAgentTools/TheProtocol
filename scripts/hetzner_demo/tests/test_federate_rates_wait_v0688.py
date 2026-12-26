"""V0688 87-FU: the federate step asks both frames to read their peer's card before it waits for the exchange rates, and waits ten minutes.

86-NW's sandbox check (run 1 failed at its last step, run 2 passed): a fresh frame had its first rates after about six and a half minutes, when its first read
of the peer's card was through, and the five-minute wait ended first.
    python3 -m pytest scripts/hetzner_demo/tests/test_federate_rates_wait_v0688.py -q"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import standup_federate as sf  # noqa: E402


def test_the_wait_is_ten_minutes():
    assert sf.RATES_WAIT_TRIES * sf.RATES_WAIT_SLEEP == 600


def test_the_card_sync_is_asked_for_on_the_first_try_and_again_every_minute():
    pulls, answers = [], iter([(False, "available=False")] * 13 + [(True, "available=True")])
    fn = sf.rates_wait_fn(lambda: next(answers), lambda: pulls.append(1))
    results = [fn() for _ in range(14)]
    assert len(pulls) == 3, "tries 0, 6 and 12"
    assert results[0][0] is False and results[-1] == (True, "available=True")


def test_the_line_says_what_is_being_waited_for_and_an_ok_line_does_not():
    fn = sf.rates_wait_fn(lambda: (False, "a available=False"), lambda: None)
    ok, detail = fn()
    assert not ok and "card is read first" in detail and "a available=False" in detail
    ok, detail = sf.rates_wait_fn(lambda: (True, "fine"), lambda: None)()
    assert ok and detail == "fine"


def test_the_step_waits_through_that_function_and_not_the_old_five_minutes():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "standup_federate.py")).read()
    assert "rates_wait_fn(lambda f=f: rates(f), lambda f=f: pull(f)), RATES_WAIT_TRIES, RATES_WAIT_SLEEP" in src
    assert "lambda f=f: rates(f), 30, 10)" not in src
