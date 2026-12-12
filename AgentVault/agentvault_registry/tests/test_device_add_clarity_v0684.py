"""V0684 84-DA: what the registry says to a new device that waits, and when the hourly limit on asks opens again.

* The 428 a new device receives while one of the account's enrolled devices is asked to approve it says with what the
  approval is given (that device's fingerprint or screen lock) and that a device that is not enrolled cannot approve it.
  A first device's code step is unchanged.
* `prompt_cap` refuses the fourth ask of a kind in an hour (unchanged), and now says when a new one can be asked: the
  moment the oldest of the last three asks leaves the hour, as Retry-After (seconds) and in the sentence (UTC time and
  minutes). The real queries run in tests/test_device_add_ask_limit_v0684_db.py; here the arithmetic and the sentence,
  over a session that answers as Postgres does. The time is said to the minute after the moment (unless the moment
  falls on a minute), so a retry at the minute said is let in.

RED on fe0bba062: the wording test and every at-the-limit test (Retry-After 3600, "try again later"). The control below
the limit passes there too. RED on 5764382d3: the two tests whose moment falls inside a minute (said rounded down).
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.services import device_enrollment as de

UTC = dt.timezone.utc


def _challenge(code: str = "K7Q-29M"):
    return SimpleNamespace(id="lch_1", challenge_hash="h" * 64, facts={"code": code},
                           expires_at=dt.datetime(2026, 12, 11, 12, 2, tzinfo=UTC))


def test_the_new_device_is_told_with_what_it_is_approved_and_by_which_devices():
    body = de._step_up_body(_challenge(), "an enrolled device approves a new one")
    msg = body["message"]
    assert "Approve this new device on one of your enrolled devices, with that device's fingerprint or screen lock" in msg
    assert "type the code K7Q-29M shown here" in msg
    assert "A device that is not enrolled cannot approve it." in msg
    assert body["step_up"]["methods"] == ["device"]
    assert "fingerprint of an enrolled device" in body["step_up"]["how"]


def test_a_first_devices_code_step_is_unchanged():
    body = de._step_up_body(_challenge(), "a first device takes a code from your authenticator app", methods=("totp",))
    assert body["message"] == "Enter a current code from your authenticator app to add this first device."
    assert body["step_up"]["methods"] == ["totp"]


class _Answer:
    def __init__(self, scalar=None, row=None):
        self._scalar, self._row = scalar, row

    def scalar(self):
        return self._scalar

    def first(self):
        return self._row


class _Session:
    """Answers the count, then the row of the oldest ask the limit counts (opens_at, wait_s), as the queries ask. The advisory lock
    that 83-EA takes first (one cap check per developer and kind at a time) is not a query: it is kept in `locks`, never in `asked`."""

    def __init__(self, count: int, row=None):
        self.count, self.row, self.asked, self.locks = count, row, [], []

    async def execute(self, stmt, params=None):
        if "pg_advisory_xact_lock" in str(stmt):
            self.locks.append(dict(params or {}))
            return _Answer()
        self.asked.append((str(stmt), dict(params or {})))
        return _Answer(scalar=self.count) if "count(*)" in str(stmt) else _Answer(row=self.row)


async def _refusal(session) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        await de.prompt_cap(session, SimpleNamespace(id=7))
    assert e.value.status_code == 429
    return e.value


async def test_below_the_limit_nothing_is_refused_and_no_time_is_read():
    s = _Session(count=de.PROMPTS_PER_HOUR - 1)
    await de.prompt_cap(s, SimpleNamespace(id=7))
    assert len(s.asked) == 1 and "count(*)" in s.asked[0][0]
    assert s.locks == [{"k": "device-prompt-cap:7:device_add"}], "83-EA: the one lock of this developer and kind was taken, before the count"


async def test_at_the_limit_the_refusal_names_when_the_oldest_counted_ask_leaves_the_hour():
    opens = dt.datetime(2026, 12, 11, 12, 26, 30, tzinfo=UTC)
    s = _Session(count=3, row=(opens, 1199.2))
    e = await _refusal(s)
    assert e.headers == {"Retry-After": "1200"}
    assert e.detail == ("This account was asked to approve 3 new devices in the last hour; a new one can be asked at "
                        "12:27 UTC, in 20 minutes."), "12:26:30 is said as the minute after it"
    sql, params = s.asked[1]
    assert "ORDER BY created_at DESC" in sql and params["k"] == de.PROMPTS_PER_HOUR - 1, "the third newest ask decides"
    assert params["d"] == 7 and params["a"] == de.CONFIRM_ACTION


async def test_each_kind_says_its_own_words_and_a_minute_is_one_minute():
    opens = dt.datetime(2026, 12, 11, 23, 59, 40, tzinfo=UTC)
    with pytest.raises(HTTPException) as e:
        await de.prompt_cap(_Session(count=4, row=(opens, 29.6)), SimpleNamespace(id=7), de.REMOVE_ACTION)
    assert e.value.headers == {"Retry-After": "30"}
    assert e.value.detail == ("This account was asked to confirm 3 device removals in the last hour; a new one can be "
                              "asked at 00:00 UTC, in 1 minute."), "23:59:40 is said as the minute after it"


async def test_a_moment_already_reached_still_says_a_second_and_a_naive_time_is_read_as_utc():
    e = await _refusal(_Session(count=3, row=(dt.datetime(2026, 12, 11, 9, 5), -0.4)))
    assert e.headers == {"Retry-After": "1"}
    assert e.detail.endswith("a new one can be asked at 09:05 UTC, in 1 minute."), "a moment on the minute is that minute"


async def test_a_limit_whose_ask_cannot_be_read_back_says_the_whole_hour():
    e = await _refusal(_Session(count=3, row=None))
    assert e.headers == {"Retry-After": "3600"}
    assert e.detail.endswith("in the last hour; a new one can be asked in 60 minutes.")
