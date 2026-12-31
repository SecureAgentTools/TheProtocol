"""89-MT14: chapter 24's daily cap says what the gate does.

The day's sum counts from the moment the cap is set: a payment is written into it only while the agent's policy bounds the day
(services/spend_taken.take_day), so what was paid before is not part of it. An owner who wants no more payments today sets the
cap to 0: the gate's own check (agent_authz.check_spend_policy) refuses every payment under it (used + amount > 0). Both are
asked of the gate's own functions; the page must say them right after the cap's first sentence.
"""
from __future__ import annotations

import re
import types
from decimal import Decimal
from pathlib import Path

import pytest

from agentvault_registry import agent_authz
from agentvault_registry.services import spend_taken

_HERE = Path(__file__).resolve().parent
CHAPTER = (_HERE.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "assets" / "docs" / "oracle"
           / "24_ironkey.md")
FIRST = ("- **Daily cap** (`max_per_day`): what the agent committed itself to over the last 24 hours, plus the new amount, may not "
         "exceed it.")
SAID = ("It counts from the moment the cap is set: payments made before that are not part of the sum. An owner who wants no more "
        "payments today sets the cap to 0.")
PAYER = "did:theprotocol:sbx-alpha.test:payer-mt14"


def _policy(**over):
    row = dict(max_per_tx=None, max_per_day=None, allowed_currencies=None, counterparty_mode="any", counterparty_allow=None,
               require_approval_above=None, rate_per_hour=None, geo_allow=None)
    row.update(over)
    return types.SimpleNamespace(**row)


class _PolicyDb:
    """The policy row the gate reads, and nothing else."""

    def __init__(self, policy):
        self.policy = policy

    async def execute(self, *_a, **_k):
        return types.SimpleNamespace(first=lambda: self.policy)


class _DayDb:
    """take_day's reads and writes: the policy's day cap, the day's sum, and the statements it ran."""

    def __init__(self, cap, used=Decimal("0")):
        self.cap, self.used, self.ran = cap, used, []

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.ran.append(sql)
        if "SELECT max_per_day" in sql:    # V0691 91-GL: the row with the lower day and the higher one an owner may have written (none here)
            return types.SimpleNamespace(scalar=lambda: self.cap, first=lambda: (self.cap, None))
        if "SUM(amount)" in sql:
            return types.SimpleNamespace(scalar=lambda: self.used)
        if "INSERT INTO agent_spend_admitted" in sql:
            return types.SimpleNamespace(scalar=lambda: 7)
        return types.SimpleNamespace(scalar=lambda: None)


async def _ask(monkeypatch, policy, amount, *, used=Decimal("0")):
    async def day_used(_db, _did):
        return used
    monkeypatch.setattr(spend_taken, "day_used", day_used)      # check_spend_policy imports it at the call
    return await agent_authz.check_spend_policy(_PolicyDb(policy), PAYER, amount, currency="SBXA",
                                                counterparty_did="did:theprotocol:sbx-alpha.test:payee-mt14", same_registry=True)


def test_the_page_says_it_right_after_the_caps_first_sentence():
    assert CHAPTER.exists(), "oracle/24_ironkey.md does not exist"
    flat = re.sub(r"\s+", " ", CHAPTER.read_text(encoding="utf-8"))
    assert flat.count(FIRST) == 1 and f"{FIRST} {SAID}" in flat, "chapter 24's daily cap does not say when it counts and what 0 does"


@pytest.mark.parametrize("amount", ["0.000001", "1", "1000"])
async def test_a_cap_of_0_refuses_every_payment(monkeypatch, amount):
    ok, why = await _ask(monkeypatch, _policy(max_per_day=Decimal("0")), amount)
    assert not ok and why == "per_day_cap_exceeded:max=0,used_24h=0", (ok, why)


@pytest.mark.parametrize("cap", [None, Decimal("5")])
async def test_without_a_cap_or_under_one_the_same_payment_passes(monkeypatch, cap):
    assert await _ask(monkeypatch, _policy(max_per_day=cap), "1") == (True, None)


async def test_the_sum_takes_nothing_while_no_cap_stands_and_a_cap_of_0_takes_nothing_either():
    open_day = _DayDb(cap=None)
    assert await spend_taken.take_day(open_day, [PAYER], "3", refuse=True) == ([], None)
    assert not any("INSERT" in s for s in open_day.ran), "a payment without a day cap is written into the day's sum"
    shut = _DayDb(cap=Decimal("0"))
    assert await spend_taken.take_day(shut, [PAYER], "3", refuse=True) == ([], "per_day_cap_exceeded:max=0,used_24h=0")
    assert not any("INSERT" in s for s in shut.ran)
    counted = _DayDb(cap=Decimal("5"))
    assert await spend_taken.take_day(counted, [PAYER], "3", refuse=True) == ([7], None), "the control: under a cap it is written"
